/* Read-only same-origin history, synchronously polled by Qt. Never sends. */
(function(cfg,readAccount){
 'use strict';
 const SLOT='__duoduo_pdd_receipt_reads_v1__',BRAND='duoduo-pdd-receipt-read-v1';
 const object=v=>v!==null&&typeof v==='object';
 if(!object(cfg))cfg={};
 const own=(o,k)=>{if(!object(o))return;const d=Object.getOwnPropertyDescriptor(o,k);return d&&Object.hasOwn(d,'value')?d.value:undefined;};
 const id=v=>typeof v==='string'&&v.length>0&&v.length<=256&&v===v.trim()&&!/[\x00-\x20\x7f-\x9f]/.test(v);
 const result=(status,verified,raw=null,reason=null)=>({schema_version:1,platform:'pinduoduo',source:'official_pdd_receipt_reconcile',
  status,can_send:false,read_token:cfg.readToken,request_id:cfg.requestId,document_epoch:cfg.documentEpoch,
  identity:{shop_id:cfg.shopId,operator_id:cfg.operatorId},account_verified:verified,raw,...(reason?{reason}:{})});
 const route=()=>location.protocol==='https:'&&location.hostname==='mms.pinduoduo.com'&&(!location.port||location.port==='443')&&location.pathname==='/chat-merchant/index.html';
 const account=()=>{const a=readAccount(),identity=own(a,'identity'),diagnostics=own(a,'account_diagnostics');
  return route()&&String(performance.timeOrigin)===cfg.documentEpoch&&own(a,'schema_version')===1&&own(a,'platform')==='pinduoduo'&&
   own(a,'account_identity_verified')===true&&Array.isArray(diagnostics)&&diagnostics.length===0&&
   own(identity,'shop_id')===cfg.shopId&&own(identity,'operator_id')===cfg.operatorId;};
 let slots,item;
 try{
  if(!object(cfg)||typeof cfg.readToken!=='string'||!/^[a-f0-9]{32}$/.test(cfg.readToken)||!Number.isSafeInteger(cfg.requestId)||cfg.requestId<=0||
   ![cfg.shopId,cfg.operatorId,cfg.customerId,cfg.sourceMessageId].every(id)||typeof cfg.documentEpoch!=='string'||cfg.documentEpoch.length>32||
   !/^\d+(?:\.\d+)?$/.test(cfg.documentEpoch)||!Number.isSafeInteger(cfg.timeoutMs)||cfg.timeoutMs<1||cfg.timeoutMs>(cfg.ttlMs>15000?24000:12000)||
   !Number.isSafeInteger(cfg.ttlMs)||cfg.ttlMs<1000||cfg.ttlMs>30000||
   !Number.isSafeInteger(cfg.startedAtMs)||!Number.isSafeInteger(cfg.expiresAtMs)||cfg.startedAtMs<=0||
   cfg.expiresAtMs-cfg.startedAtMs!==cfg.ttlMs||typeof readAccount!=='function')return result('REJECTED',false);
  const descriptor=Object.getOwnPropertyDescriptor(window,SLOT);
  if(descriptor&&!Object.hasOwn(descriptor,'value'))return result('REJECTED',false);
  slots=descriptor&&descriptor.value;
  if(slots!==undefined&&(!(slots instanceof Map)||own(slots,'receiptBrand')!==BRAND))return result('REJECTED',false);
  if(!account()){
   if(slots){item=slots.get(cfg.readToken);if(item){if(item.abort)item.abort.abort();item.raw=null;item.status='REJECTED';}}
   return result('REJECTED',false);
  }
  if(!slots){slots=new Map();Object.defineProperty(slots,'receiptBrand',{value:BRAND});
   Object.defineProperty(window,SLOT,{value:slots,writable:false,configurable:true,enumerable:false});}
  const now=Date.now();if(!Number.isFinite(now)||now<cfg.startedAtMs||now>=cfg.expiresAtMs){
   item=slots.get(cfg.readToken);if(item){if(item.abort)item.abort.abort();item.raw=null;item.status='REJECTED';}
   return result('REJECTED',false);}
  for(const [key,value] of slots){if(!value||now>=value.expires){if(value&&value.abort)value.abort.abort();slots.delete(key);}}
  item=slots.get(cfg.readToken);
  const matches=value=>value&&value.requestId===cfg.requestId&&value.shop===cfg.shopId&&value.operator===cfg.operatorId&&
   value.customer===cfg.customerId&&value.source===cfg.sourceMessageId&&value.epoch===cfg.documentEpoch&&
   value.started===cfg.startedAtMs&&value.expires===cfg.expiresAtMs;
  if(item){if(!matches(item)||Date.now()>=item.expires||!account()){if(item.abort)item.abort.abort();item.raw=null;item.status='REJECTED';return result('REJECTED',false);}
   return result(item.status,true,item.status==='READY'?item.raw:null,item.status==='REJECTED'?item.reason:null);}
  if(slots.size>=64)return result('REJECTED',true);
  // Queueing runJavaScript can take seconds. Give the actual fetch its own
  // budget while leaving part of the original ticket for final account proof.
  const finalCheckReserve=cfg.timeoutMs>8000?2500:1500;
  const budget=Math.min(cfg.timeoutMs,cfg.expiresAtMs-now-Math.min(finalCheckReserve,Math.floor(cfg.ttlMs/2)));
  if(budget<=0)return result('REJECTED',true,null,'RECEIPT_HISTORY_TIMEOUT');
  const deadline=now+budget;
  const abort=new AbortController();
  item={requestId:cfg.requestId,shop:cfg.shopId,operator:cfg.operatorId,customer:cfg.customerId,
   source:cfg.sourceMessageId,epoch:cfg.documentEpoch,
   started:cfg.startedAtMs,expires:cfg.expiresAtMs,status:'PENDING',raw:null,abort};
  slots.set(cfg.readToken,item);
  const current=()=>slots.get(cfg.readToken)===item&&Object.getOwnPropertyDescriptor(window,SLOT)?.value===slots&&
   Date.now()>=item.started&&Date.now()<deadline&&!abort.signal.aborted&&matches(item)&&item.status==='PENDING'&&account();
  const rejected=reason=>{item.raw=null;item.reason=reason;item.status='REJECTED';};
  const timedOut=()=>abort.signal.aborted||Date.now()>=deadline;
  const staleReason=()=>timedOut()?'RECEIPT_HISTORY_TIMEOUT':'RECEIPT_HISTORY_SCOPE_CHANGED';
  const timer=setTimeout(()=>abort.abort(),budget);
  const fetchPage=(startMsgId,pageRequest)=>fetch('/plateau/chat/list',{method:'POST',credentials:'same-origin',redirect:'error',cache:'no-store',signal:abort.signal,
   headers:{'Content-Type':'application/json'},body:JSON.stringify({client:'WEB',data:{cmd:'list',request_id:pageRequest,
    list:{with:{role:'user',id:cfg.customerId},start_msg_id:startMsgId,start_index:0,size:11},notUpdateUnreplyTs:true}})});
  const selectFields=(value,keys)=>Object.fromEntries(keys.filter(key=>Object.hasOwn(value,key)).map(key=>[key,value[key]]));
  const rowEvidence=row=>{
   const proof=selectFields(row,['type','content','ts','pre_msg_id','manual_reply','is_aut',
    'template_name','conv_silent','no_unreply_hint','from','to']);
   if(own(row,'type')===31&&!Object.hasOwn(row,'template_name')){
    const info=own(row,'info'), items=own(info,'mall_item_content');
    proof.payment_notice=[own(info,'version'),Array.isArray(items)&&items.some(item=>own(item,'type')==='menu_item')];
   }
   if(own(row,'type')===31&&own(row,'template_name')==='delay_ship_3_d_urge_mall_b_c'){
    const info=own(row,'info'),parts=key=>{const list=own(info,key);
     return Array.isArray(list)?list.map(item=>[own(item,'type'),own(item,'text')]):null;};
    proof.shipping_notice=[own(info,'version'),own(info,'mall_content'),parts('item_content'),parts('mall_item_content')];
   }
   if(([0,1].includes(own(row,'type'))&&own(own(row,'from'),'role')==='user')||proof.shipping_notice){
    proof.source_flags=selectFields(row,['is_system_hint','is_system_hint_mall','is_system_hint_user',
     'system_hint','no_reply_hint','is_system_message','is_system']);
    proof.context_present=[Object.hasOwn(row,'context'),Object.hasOwn(row,'mall_context')];
   }
   for(const side of ['from','to']){
    if(object(proof[side])&&!Array.isArray(proof[side])){
     proof[side]=selectFields(proof[side],['role','uid','mall_id','csid']);
    }
   }
   return JSON.stringify(proof);
  };
  // 源买家消息可能已滚出最近一页（会话继续增长时 11 条窗口装不下），沿
  // start_msg_id 锚点向后翻页（时间预算内最多 6 页），把各页合并成一个
  // 与官方响应同形的 messages 列表后再 READY，证明逻辑不变。
  (async()=>{
   try{
    const collected=[],seen=new Map();
    let anchor=null,first=null;
    for(let page=0;page<6;page++){
     if(Date.now()>=deadline||!current())break;
     const pageRequest=cfg.requestId+page;
     if(!Number.isSafeInteger(pageRequest)||pageRequest<=0)break;
     const response=await fetchPage(anchor,pageRequest);
     if(!current()){rejected(staleReason());return;}
     if(response.status!==200){rejected('RECEIPT_HISTORY_HTTP_ERROR');return;}
     // Bounded response body; the Python parser independently checks every row.
     const body=await response.text();
     if(!current()){rejected(staleReason());return;}
     if(body.length>262144){rejected('RECEIPT_HISTORY_ROWS_INVALID');return;}
     let raw;try{raw=JSON.parse(body);}catch(_){rejected('RECEIPT_HISTORY_ENVELOPE_INVALID');return;}
     const data=own(raw,'result');
     const replyRequest=own(data,'request_id');
     if(own(raw,'success')!==true||!object(data)||own(data,'response')!=='list'||own(data,'result')!=='ok'||
      (replyRequest!==pageRequest&&replyRequest!==String(pageRequest))||
      [raw,data].some(value=>['error_code','errorCode'].some(key=>own(value,key)!==undefined&&own(value,key)!==0))){
      rejected('RECEIPT_HISTORY_ENVELOPE_INVALID');return;}
     const rows=own(data,'messages');
     if(!Array.isArray(rows)||rows.length>11||rows.some(row=>!object(row)||Array.isArray(row))){
      rejected('RECEIPT_HISTORY_ROWS_INVALID');return;}
     if(first===null)first=raw;
     const pageIds=new Set();
     let fresh=0;
     for(const row of rows){
      const mid=own(row,'msg_id');
      if(typeof mid!=='string'&&(!Number.isSafeInteger(mid)||mid<=0))continue;
      const key=String(mid);
      // A cursor overlap is safe only if the fields used by _history_proof agree.
      // Dropping other repeats would hide ambiguous platform proof from Python.
      if(pageIds.has(key)||(seen.has(key)&&rowEvidence(seen.get(key))!==rowEvidence(row))){
       rejected('RECEIPT_HISTORY_ROWS_INVALID');return;
      }
      pageIds.add(key);
      if(seen.has(key))continue;
      seen.set(key,row);collected.push(row);fresh++;
     }
     // A reply older than its source cannot satisfy the receipt proof.
     if(seen.has(cfg.sourceMessageId)||rows.length<11||fresh===0)break;
     const anchorId=own(rows[rows.length-1],'msg_id');
     if(anchorId===undefined||anchorId===null)break;
     anchor=anchorId;
    }
    if(!current()||first===null){rejected(staleReason());return;}
    const out=JSON.parse(JSON.stringify(first));
    out.result.messages=collected;
    item.raw=out;item.status='READY';
   }catch(_){rejected(timedOut()?'RECEIPT_HISTORY_TIMEOUT':'RECEIPT_HISTORY_FETCH_FAILED');}
  })().finally(()=>{clearTimeout(timer);item.abort=null;});
  return result('PENDING',true);
 }catch(_){if(item)item.status='REJECTED';return result('REJECTED',false);}
})
