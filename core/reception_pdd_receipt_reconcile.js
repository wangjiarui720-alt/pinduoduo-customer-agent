/* Read-only same-origin history, synchronously polled by Qt. Never sends. */
(function(cfg,readAccount){
 'use strict';
 const SLOT='__duoduo_pdd_receipt_reads_v1__',BRAND='duoduo-pdd-receipt-read-v1';
 const object=v=>v!==null&&typeof v==='object';
 if(!object(cfg))cfg={};
 const own=(o,k)=>{if(!object(o))return;const d=Object.getOwnPropertyDescriptor(o,k);return d&&Object.hasOwn(d,'value')?d.value:undefined;};
 const id=v=>typeof v==='string'&&v.length>0&&v.length<=256&&v===v.trim()&&!/[\x00-\x20\x7f-\x9f]/.test(v);
 const result=(status,verified,raw=null)=>({schema_version:1,platform:'pinduoduo',source:'official_pdd_receipt_reconcile',
  status,can_send:false,read_token:cfg.readToken,request_id:cfg.requestId,document_epoch:cfg.documentEpoch,
  identity:{shop_id:cfg.shopId,operator_id:cfg.operatorId},account_verified:verified,raw});
 const route=()=>location.protocol==='https:'&&location.hostname==='mms.pinduoduo.com'&&(!location.port||location.port==='443')&&location.pathname==='/chat-merchant/index.html';
 const account=()=>{const a=readAccount(),identity=own(a,'identity'),diagnostics=own(a,'account_diagnostics');
  return route()&&String(performance.timeOrigin)===cfg.documentEpoch&&own(a,'schema_version')===1&&own(a,'platform')==='pinduoduo'&&
   own(a,'account_identity_verified')===true&&Array.isArray(diagnostics)&&diagnostics.length===0&&
   own(identity,'shop_id')===cfg.shopId&&own(identity,'operator_id')===cfg.operatorId;};
 let slots,item;
 try{
  if(!object(cfg)||typeof cfg.readToken!=='string'||!/^[a-f0-9]{32}$/.test(cfg.readToken)||!Number.isSafeInteger(cfg.requestId)||cfg.requestId<=0||
   ![cfg.shopId,cfg.operatorId,cfg.customerId].every(id)||typeof cfg.documentEpoch!=='string'||cfg.documentEpoch.length>32||
   !/^\d+(?:\.\d+)?$/.test(cfg.documentEpoch)||!Number.isSafeInteger(cfg.timeoutMs)||cfg.timeoutMs<1||cfg.timeoutMs>4000||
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
   value.customer===cfg.customerId&&value.epoch===cfg.documentEpoch&&value.started===cfg.startedAtMs&&value.expires===cfg.expiresAtMs;
  if(item){if(!matches(item)||Date.now()>=item.expires||!account()){if(item.abort)item.abort.abort();item.raw=null;item.status='REJECTED';return result('REJECTED',false);}
   return result(item.status,true,item.status==='READY'?item.raw:null);}
  if(slots.size>=64)return result('REJECTED',true);
  const abort=new AbortController();
  item={requestId:cfg.requestId,shop:cfg.shopId,operator:cfg.operatorId,customer:cfg.customerId,epoch:cfg.documentEpoch,
   started:cfg.startedAtMs,expires:cfg.expiresAtMs,status:'PENDING',raw:null,abort};
  slots.set(cfg.readToken,item);
  const current=()=>slots.get(cfg.readToken)===item&&Object.getOwnPropertyDescriptor(window,SLOT)?.value===slots&&
   Date.now()>=item.started&&Date.now()<item.expires&&!abort.signal.aborted&&matches(item)&&item.status==='PENDING'&&account();
  const timer=setTimeout(()=>abort.abort(),cfg.timeoutMs);
  const fetchPage=(startMsgId,pageRequest)=>fetch('/plateau/chat/list',{method:'POST',credentials:'same-origin',redirect:'error',cache:'no-store',signal:abort.signal,
   headers:{'Content-Type':'application/json'},body:JSON.stringify({client:'WEB',data:{cmd:'list',request_id:pageRequest,
    list:{with:{role:'user',id:cfg.customerId},start_msg_id:startMsgId,start_index:0,size:11},notUpdateUnreplyTs:true}})});
  // 源买家消息可能已滚出最近一页（会话继续增长时 11 条窗口装不下），沿
  // start_msg_id 锚点向后翻页（时间预算内最多 6 页），把各页合并成一个
  // 与官方响应同形的 messages 列表后再 READY，证明逻辑不变。
  const deadline=cfg.startedAtMs+cfg.timeoutMs-250;
  (async()=>{
   try{
    let collected=[],seen=new Set(),anchor=null,first=null;
    for(let page=0;page<6;page++){
     if(Date.now()>=deadline||!current())break;
     const pageRequest=cfg.requestId+page;
     if(!Number.isSafeInteger(pageRequest)||pageRequest<=0)break;
     const response=await fetchPage(anchor,pageRequest);
     if(response.status!==200||!current()){item.status='REJECTED';return;}
     // Bounded response body; the Python parser independently checks every row.
     const body=await response.text();
     if(body.length>262144||!current()){item.status='REJECTED';return;}
     let raw;try{raw=JSON.parse(body);}catch(_){item.status='REJECTED';return;}
     const data=own(raw,'result');
     if(own(raw,'success')!==true||!object(data)||own(data,'response')!=='list'||own(data,'result')!=='ok'||
      String(own(data,'request_id'))!==String(pageRequest)||
      [raw,data].some(value=>own(value,'error_code')!==undefined&&own(value,'error_code')!==0)||!current()){
      item.status='REJECTED';return;}
     const rows=own(data,'messages');
     if(!Array.isArray(rows)||rows.length>11||rows.some(row=>!object(row))){item.status='REJECTED';return;}
     if(first===null)first=raw;
     let fresh=0;
     for(const row of rows){const mid=own(row,'msg_id');const key=mid===undefined||mid===null?null:String(mid);
      if(key===null||seen.has(key))continue;seen.add(key);collected.push(row);fresh++;}
     if(rows.length<11||fresh===0)break;
     const anchorId=own(rows[rows.length-1],'msg_id');
     if(anchorId===undefined||anchorId===null)break;
     anchor=anchorId;
    }
    if(!current()||first===null){item.status='REJECTED';return;}
    const out=JSON.parse(JSON.stringify(first));
    out.result.messages=collected;
    item.raw=out;item.status='READY';
   }catch(_){item.status='REJECTED';}
  })().finally(()=>{clearTimeout(timer);item.abort=null;});
  return result('PENDING',true);
 }catch(_){if(item)item.status='REJECTED';return result('REJECTED',false);}
})
