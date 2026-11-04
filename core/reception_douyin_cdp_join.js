/* CDP candidate/current-MST correlation only. No Subject, socket or sender. */
(function(action,cfg,candidate,readAccount){
"use strict";
const SLOT='__duoduo_cdp_join_v4__',BRAND='duoduo-cdp-join-v4',L={ops:500000,groups:256,messages:16384,perGroup:4096,known:32768,symbols:8};
const HAS=Map.prototype.has,GET=Map.prototype.get,ENTRIES=Map.prototype.entries,SIZE=Object.getOwnPropertyDescriptor(Map.prototype,'size').get,
 NEXT=Object.getPrototypeOf(ENTRIES.call(new Map())).next,HALT={},BAD={};let operations=0;
const SHAS=Set.prototype.has,SADD=Set.prototype.add,SVALUES=Set.prototype.values,SSIZE=Object.getOwnPropertyDescriptor(Set.prototype,'size').get,
 SNEXT=Object.getPrototypeOf(SVALUES.call(new Set())).next;
const object=o=>o!==null&&typeof o==='object',step=()=>{if(++operations>L.ops)throw HALT;};
const own=(o,k)=>{if(!object(o))return {ok:false};step();const d=Object.getOwnPropertyDescriptor(o,k);return d&&Object.hasOwn(d,'value')?{ok:true,value:d.value}:{ok:false};};
const val=(o,k)=>{const d=own(o,k);return d.ok?d.value:undefined;},path=(o,ks)=>{for(let i=0;i<ks.length;i++)o=val(o,ks[i]);return o;};
const id=x=>typeof x==='string'&&x.length>0&&x.length<=256&&x===x.trim()&&!/[\x00-\x1f\x7f]/.test(x)&&!/^(0|-1|none|null|undefined|unknown)$/i.test(x);
const has=(m,k)=>{step();return HAS.call(m,k);},get=(m,k)=>{step();return GET.call(m,k);},unwrap=e=>path(e,['value_','storedValue']);
const admin=o=>{if(!object(o))return;step();const syms=Object.getOwnPropertySymbols(o);if(syms.length>L.symbols)throw HALT;
 let key,n=0;for(let i=0;i<syms.length;i++)if(/mobx/i.test(Symbol.prototype.toString.call(syms[i]))){key=syms[i];n++;}
 if(n!==1)return;const a=path(o,[key,'values_']);try{has(a,null);return a;}catch(e){if(e===HALT)throw e;}};
const mval=(o,k)=>{const a=admin(o);return a&&has(a,k)?unwrap(get(a,k)):undefined;};
const map=o=>{try{has(o,null);return o;}catch(e){if(e===HALT)throw e;}const b=val(o,'data_');try{has(b,null);return b;}catch(e){if(e===HALT)throw e;}};
const size=m=>{step();const n=SIZE.call(m);if(!Number.isSafeInteger(n)||n<0||n>1000000)throw BAD;return n;};
const next=it=>{step();return NEXT.call(it);};
const shas=(s,k)=>{step();return SHAS.call(s,k);},sadd=(s,k)=>{step();SADD.call(s,k);},ssize=s=>{step();return SSIZE.call(s);};
const plainSet=(s,limit)=>{try{step();const n=SSIZE.call(s);return Object.getPrototypeOf(s)===Set.prototype&&
 Object.getOwnPropertyNames(s).length===0&&Object.getOwnPropertySymbols(s).length===0&&n<=limit;}catch(e){if(e===HALT)throw e;return false;}};
const token=t=>typeof t==='string'&&/^[0-9a-f]{32}$/.test(t);
const validState=s=>{if(!object(s)||Object.getPrototypeOf(s)!==Object.prototype||Object.getOwnPropertySymbols(s).length!==0)return false;
 const keys=['brand','token','shop','operator','documentEpoch','refs','known','loaded_count','exclusion','active','status','busy','expires','retired'];
 const names=Object.getOwnPropertyNames(s);if(names.length!==keys.length||names.some(k=>!keys.includes(k)))return false;
 for(let i=0;i<keys.length;i++)if(!own(s,keys[i]).ok)return false;
 if(s.brand!==BRAND||!token(s.token)||!id(s.shop)||!id(s.operator)||typeof s.documentEpoch!=='string'||s.documentEpoch.length>32||
  !/^\d+(?:\.\d+)?$/.test(s.documentEpoch)||!plainSet(s.known,L.known)||!plainSet(s.retired,256)||
  !Number.isInteger(s.loaded_count)||s.loaded_count<0||s.loaded_count>ssize(s.known)||s.exclusion!==true||
  typeof s.active!=='boolean'||typeof s.busy!=='boolean'||!Number.isFinite(s.expires)||s.expires<0||
  !['ACTIVE','STOPPED','EXPIRED','BLOCKED','ERROR'].includes(s.status)||(s.active&&s.status!=='ACTIVE'))return false;
 const r=s.refs;if(!object(r)||Object.getPrototypeOf(r)!==Object.prototype||Object.getOwnPropertySymbols(r).length!==0)return false;
 const rk=['context','root','info','groups','conversations'],rn=Object.getOwnPropertyNames(r);
 if(rn.length!==rk.length||rn.some(k=>!rk.includes(k)))return false;
 for(let i=0;i<rk.length;i++){const d=own(r,rk[i]);if(!d.ok||!object(d.value))return false;}
 const it=SVALUES.call(s.retired),n=ssize(s.retired);for(let i=0;i<n;i++){step();const x=SNEXT.call(it);if(x.done||!token(x.value))return false;}
 return true;};
const retiredCopy=s=>{const out=new Set();if(s){const it=SVALUES.call(s.retired),n=ssize(s.retired);
 for(let i=0;i<n;i++){step();const x=SNEXT.call(it);if(x.done||!token(x.value))throw BAD;sadd(out,x.value);}sadd(out,s.token);}return out;};
const clock=()=>{const n=performance.now();return Number.isFinite(n)&&n>=0?n:null;};
const epoch=()=>{const n=performance.timeOrigin;return Number.isFinite(n)&&n>0?String(n):null;};
const route=()=>location.protocol==='https:'&&location.hostname==='im.jinritemai.com'&&(!location.port||location.port==='443')&&location.pathname.replace(/\/$/,'')==='/pc_seller_v2/main/workspace';
const refs=()=>{const context=path(window,['__monaGlobalStore','data','initContextData']),root=path(context,['Store','instance']),info=mval(root,'conversationsInfo');
 return {context,root,info,groups:map(mval(info,'messagesByConversationId')),conversations:map(mval(info,'conversationMap'))};};
const cache=r=>{const a=mval(r.info,'isInitPulling'),b=mval(r.info,'isPullingConversations');return {verified:typeof a==='boolean'&&typeof b==='boolean',busy:a===true||b===true};};
const same=(a,b)=>['context','root','info','groups','conversations'].every(k=>a[k]===b[k]);
const account=()=>{if(typeof readAccount!=='function')return false;const a=readAccount(),i=val(a,'identity'),ds=val(a,'account_diagnostics');
 return val(a,'schema_version')===1&&val(a,'platform')==='douyin'&&val(a,'account_identity_verified')===true&&Array.isArray(ds)&&val(ds,'length')===0&&
  val(i,'shop_id')===cfg.shopId&&val(i,'operator_id')===cfg.operatorId;};
const out={schema_version:1,platform:'douyin',source:'owned_cdp_mst_join',delivery_contract:'owned_store_cdp_text_delivery_v4',private_payload:true,readonly:true,
 text_exported:false,can_send:false,action,status:'BLOCKED',document_epoch:'',account_verified:false,source_verified:false,document_matches:false,
 active:false,loaded_id_exclusion_verified:false,loaded_id_count:0,event:null,diagnostics:[]};
const warn=c=>{if(!out.diagnostics.includes(c))out.diagnostics.push(c);};
let state;
const close=(status,code)=>{if(state){state.active=false;state.status=status;}out.status=status;out.active=false;out.event=null;if(code)warn(code);};
const expose=()=>{if(state){out.active=state.active;out.loaded_id_count=state.loaded_count;out.loaded_id_exclusion_verified=state.exclusion;}
 return out;};
const live=()=>{const at=clock();if(at===null||at>=state.expires){close(at===null?'ERROR':'EXPIRED',at===null?'CDP_JOIN_CLOCK_UNVERIFIED':null);return false;}
 out.document_matches=epoch()===state.documentEpoch&&route();if(!out.document_matches){close('BLOCKED','CDP_JOIN_DOCUMENT_CHANGED');return false;}
 out.account_verified=account();if(!out.account_verified){close('BLOCKED','CDP_JOIN_ACCOUNT_CHANGED');return false;}
 const r=refs(),c=cache(r);out.source_verified=same(r,state.refs)&&c.verified;if(!out.source_verified){close('BLOCKED','CDP_JOIN_SOURCE_CHANGED');return false;}
 state.busy=c.busy;return true;};
const loaded=r=>{const ids=new Set(),n=size(r.groups);if(n>L.groups)throw HALT;let total=0;const it=ENTRIES.call(r.groups);
 for(let i=0;i<n;i++){const item=next(it);if(item.done)throw BAD;const key=item.value[0],group=unwrap(item.value[1]),m=map(mval(group,'map'));
  if(!id(key)||!m)throw BAD;const count=size(m);if(total+count>L.messages)throw HALT;total+=count;const mi=ENTRIES.call(m);
  for(let j=0;j<count;j++){const x=next(mi);if(x.done)throw BAD;const model=unwrap(x.value[1]),server=mval(model,'serverId'),conv=mval(model,'conversationId');
   if(id(server)){if(conv!==key)throw BAD;sadd(ids,server);}}
  if(size(m)!==count)throw BAD;}
 if(size(r.groups)!==n)throw BAD;return ids;};
const occurrences=(r,server)=>{const n=size(r.groups);if(n>L.groups)throw HALT;let total=0,count=0;const it=ENTRIES.call(r.groups);
 for(let i=0;i<n;i++){const item=next(it);if(item.done)throw BAD;const group=unwrap(item.value[1]),m=map(mval(group,'map'));if(!m)throw BAD;
  const sizeBefore=size(m);if(total+sizeBefore>L.messages)throw HALT;total+=sizeBefore;const mi=ENTRIES.call(m);
  for(let j=0;j<sizeBefore;j++){const x=next(mi);if(x.done)throw BAD;if(mval(unwrap(x.value[1]),'serverId')===server)count++;}
  if(size(m)!==sizeBefore)throw BAD;}
 if(size(r.groups)!==n)throw BAD;return count;};
try{
 if(!['preflight','start','poll','join','stop'].includes(action)||!cfg||!id(cfg.shopId)||!id(cfg.operatorId)||
  typeof cfg.ownerToken!=='string'||!/^[0-9a-f]{32}$/.test(cfg.ownerToken)||typeof cfg.documentEpoch!=='string'||cfg.documentEpoch.length>32||!/^\d+(?:\.\d+)?$/.test(cfg.documentEpoch)||
  !Number.isInteger(cfg.leaseMs)||cfg.leaseMs<1000||cfg.leaseMs>300000){warn('CDP_JOIN_CONFIG_INVALID');return out;}
 out.document_epoch=cfg.documentEpoch;const slot=own(window,SLOT);
 if(slot.ok&&!validState(slot.value)){warn('CDP_JOIN_SLOT_UNOWNED');return out;}
 state=slot.ok?slot.value:null;
 if(action==='stop'){
  if(state&&state.token!==cfg.ownerToken){warn('CDP_JOIN_SLOT_UNOWNED');return out;}
  close('STOPPED');return expose();}
 if(action==='preflight'||action==='start'){
  out.document_matches=route()&&epoch()===cfg.documentEpoch;out.account_verified=account();
  if(!out.document_matches||!out.account_verified){warn('CDP_JOIN_SCOPE_UNVERIFIED');return out;}
  const r=refs(),c=cache(r);out.source_verified=!!r.groups&&!!r.conversations&&c.verified;
  if(!out.source_verified||c.busy){warn('CDP_JOIN_CACHE_NOT_READY');return out;}
  if(action==='preflight'){out.status='READY';return out;}
  if(state&&state.token===cfg.ownerToken){out.status=state.active?'ACTIVE':state.status;return expose();}
  if(state&&state.active){warn('CDP_JOIN_SLOT_UNOWNED');return out;}
  if(state&&shas(state.retired,cfg.ownerToken)){warn('CDP_JOIN_TOKEN_RETIRED');return out;}
  if(state&&ssize(state.retired)>=256){warn('CDP_JOIN_CAPACITY');return out;}
  const known=loaded(r),after=refs(),current=cache(after);
  if(!account()||!same(r,after)||!current.verified||current.busy||epoch()!==cfg.documentEpoch){warn('CDP_JOIN_SCOPE_CHANGED');return out;}
  const at=clock();if(at===null)throw BAD;
  const retired=retiredCopy(state);
  state={brand:BRAND,token:cfg.ownerToken,shop:cfg.shopId,operator:cfg.operatorId,documentEpoch:cfg.documentEpoch,
   refs:r,known,loaded_count:ssize(known),exclusion:true,active:true,status:'ACTIVE',busy:false,expires:at+cfg.leaseMs,retired};
  Object.defineProperty(window,SLOT,{value:state,writable:false,enumerable:false,configurable:true});out.status='STARTED';return expose();
 }
 if(!state||state.token!==cfg.ownerToken){warn('CDP_JOIN_NOT_STARTED');return out;}
 if(state.shop!==cfg.shopId||state.operator!==cfg.operatorId||state.documentEpoch!==cfg.documentEpoch){close('BLOCKED','CDP_JOIN_SCOPE_CHANGED');return expose();}
 if(!state.active){out.status=state.status;return expose();}if(!live())return expose();
 out.status=state.busy?'BUSY':'ACTIVE';
 if(action==='join'){
  if(!candidate||!id(candidate.message_id)||!id(candidate.conversation_id)||candidate.shop_id!==cfg.shopId||candidate.protocol_buyer!==true||
    typeof candidate.text!=='string'||!candidate.text.trim()||candidate.text.length>8000||!Number.isInteger(candidate.sequence)||candidate.sequence<1||candidate.sequence>2147483647||
    (candidate.wire_buyer_id!==null&&candidate.wire_buyer_id!==undefined&&!id(candidate.wire_buyer_id))){close('BLOCKED','CDP_JOIN_CANDIDATE_UNVERIFIED');return expose();}
  if(shas(state.known,candidate.message_id)){out.status='EXCLUDED';return expose();}
  if(state.busy){state.expires=clock()+cfg.leaseMs;return expose();}
  const r=state.refs,ce=get(r.conversations,candidate.conversation_id),conversation=unwrap(ce),ge=get(r.groups,candidate.conversation_id),group=unwrap(ge),
   cv=mval(conversation,'id'),buyer=mval(conversation,'buyerId'),service=mval(conversation,'serviceEntityId'),m=map(mval(group,'map'));
  if(cv!==candidate.conversation_id||!id(buyer)||service!==cfg.shopId||!m){out.status='PENDING';return expose();}
  if(id(candidate.wire_buyer_id)&&candidate.wire_buyer_id!==buyer){close('BLOCKED','CDP_JOIN_IDENTITY_CONFLICT');return expose();}
  const n=size(m);if(n>L.perGroup)throw HALT;const it=ENTRIES.call(m);let found=null,count=0;
  for(let i=0;i<n;i++){const x=next(it);if(x.done)throw BAD;const model=unwrap(x.value[1]);if(mval(model,'serverId')!==candidate.message_id)continue;
   count++;const ext=mval(model,'ext');
   if(mval(model,'conversationId')!==cv||mval(model,'content')!==candidate.text||mval(model,'type')!==1000||mval(model,'isFakeMessage')!==false||
    val(ext,'shop_id')!==cfg.shopId||val(ext,'sender_role')!=='1'||val(ext,'security_conversation_id')!==cv||val(ext,'security_biz_conversation_id')!==cv)throw BAD;
   found=model;}
  if(count>1)throw BAD;if(!found){out.status='PENDING';return expose();}
  if(occurrences(r,candidate.message_id)!==1)throw BAD;
  if(size(m)!==n||get(r.conversations,cv)!==ce||unwrap(ce)!==conversation||get(r.groups,cv)!==ge||unwrap(ge)!==group||
   mval(conversation,'id')!==cv||mval(conversation,'buyerId')!==buyer||mval(conversation,'serviceEntityId')!==service||
   mval(found,'serverId')!==candidate.message_id||mval(found,'conversationId')!==cv||mval(found,'content')!==candidate.text)throw BAD;
  if(!live())return expose();if(state.busy){out.status='BUSY';return expose();}
  if(ssize(state.known)>=L.known)throw HALT;
  sadd(state.known,candidate.message_id);out.event={shop_id:cfg.shopId,buyer_id:buyer,conversation_id:cv,message_id:candidate.message_id,sequence:candidate.sequence};out.status='JOINED';
 }
 const at=clock();if(at===null||at>=state.expires){close(at===null?'ERROR':'EXPIRED',at===null?'CDP_JOIN_CLOCK_UNVERIFIED':null);return expose();}
 state.expires=at+cfg.leaseMs;return expose();
}catch(e){close('ERROR',e===HALT?'CDP_JOIN_BUDGET_EXCEEDED':'CDP_JOIN_READ_UNVERIFIED');return expose();}
})
