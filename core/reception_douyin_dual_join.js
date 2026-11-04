/* Independent V6 text/binary delivery/current-ObjectNode join. No codec, socket, Subject, model or sender. */
(function(action,cfg,candidate,readAccount){
"use strict";
const SLOT='__duoduo_cdp_dual_join_v6__',BRAND='duoduo-cdp-dual-join-v6',L={ops:500000,groups:256,messages:16384,perGroup:4096,known:32768,symbols:8};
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
const rawMval=(o,k)=>{const a=admin(o);return a&&has(a,k)?unwrap(get(a,k)):undefined;};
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
const out={schema_version:1,platform:'douyin',source:'owned_cdp_mst_dual_join',delivery_contract:'owned_store_cdp_dual_delivery_v6',private_payload:true,readonly:true,
 text_exported:false,can_send:false,action,status:'BLOCKED',document_epoch:'',account_verified:false,source_verified:false,document_matches:false,
 active:false,loaded_id_exclusion_verified:false,loaded_id_count:0,event:null,diagnostics:[]};
const warn=c=>{if(!out.diagnostics.includes(c))out.diagnostics.push(c);};
let state;
const close=(status,code)=>{if(state){state.active=false;state.status=status;}out.status=status;out.active=false;out.event=null;if(code)warn(code);};
const expose=()=>{if(state){out.active=state.active;out.loaded_id_count=state.loaded_count;out.loaded_id_exclusion_verified=state.exclusion;}
 return out;};
const heldState=()=>{const slot=own(window,SLOT);
 if(!slot.ok||slot.value!==state){close('BLOCKED','CDP_JOIN_SCOPE_CHANGED');return false;}
 if(!state.active){out.status=state.status;out.active=false;out.event=null;return false;}return true;};
const live=()=>{const at=clock();if(at===null||at>=state.expires){close(at===null?'ERROR':'EXPIRED',at===null?'CDP_JOIN_CLOCK_UNVERIFIED':null);return false;}
 out.document_matches=epoch()===state.documentEpoch&&route();if(!out.document_matches){close('BLOCKED','CDP_JOIN_DOCUMENT_CHANGED');return false;}
 out.account_verified=account();if(!out.account_verified){close('BLOCKED','CDP_JOIN_ACCOUNT_CHANGED');return false;}
 if(!heldState())return false;
 const r=refs(),c=cache(r);out.source_verified=same(r,state.refs)&&c.verified;if(!out.source_verified){close('BLOCKED','CDP_JOIN_SOURCE_CHANGED');return false;}
 if(!heldState())return false;state.busy=c.busy;return true;};
// These views own actual current ObjectNodes. No snapshot or synthetic model is used.
const ENTITY_VIEWS=new WeakSet();
const descriptor=(o,k)=>{if(!object(o))return {state:"unavailable",trace:[o]};step();const d=Object.getOwnPropertyDescriptor(o,k);
 if(!d)return {state:"missing",trace:[o]};if(!Object.hasOwn(d,"value"))return {state:"accessor",trace:[o,d.get,d.set]};
 return {state:"data",value:d.value,trace:[o,d.value]};};
const sameDescriptor=(a,b)=>a.state===b.state&&a.value===b.value&&a.trace.length===b.trace.length&&a.trace.every((x,i)=>x===b.trace[i]);
const entitySnapshot=entry=>{const wrapper=descriptor(entry,"value_"),node=wrapper.value,stored=descriptor(node,"storedValue"),
 children=descriptor(node,"_childNodes");let proto;
 if(children.state==="data"&&object(children.value)){step();proto=Object.getPrototypeOf(children.value);}
 const branch=stored.state==="data"&&object(stored.value)?"materialized_current_model":
 stored.state==="data"&&stored.value===undefined&&children.state==="data"&&object(children.value)&&
  (proto===Object.prototype||proto===null)?"current_children":"unverified";
 return {entry,wrapper,node,stored,children,proto,branch};};
const entity=entry=>{const view={...entitySnapshot(entry),reads:{}};ENTITY_VIEWS.add(view);return view;};
const readEntityField=(view,key)=>{let d;
 if(view.branch==="current_children"){
  const child=descriptor(view.children.value,key),stored=descriptor(child.value,"storedValue");
  d={state:child.state==="data"&&stored.state==="data"?"data":"unverified",value:stored.value,
   trace:[view.node,view.children.value,...child.trace,...stored.trace]};
 }else if(view.branch==="materialized_current_model"){
  const a=admin(view.stored.value);
  if(a&&has(a,key)){const e=get(a,key),n=descriptor(e,"value_"),v=descriptor(n.value,"storedValue");
   d={state:n.state==="data"&&v.state==="data"?"data":"unverified",value:v.value,
    trace:[view.stored.value,a,e,...n.trace,...v.trace]};
  }else d={state:"unverified",trace:[view.stored.value,a]};
 }else d={state:"unverified",trace:[view.node]};
 return d;};
const mval=(o,key)=>{if(!object(o)||!ENTITY_VIEWS.has(o))return rawMval(o,key);
 const d=readEntityField(o,key);if(!Object.hasOwn(o.reads,key))o.reads[key]=d;
 return d.state==="data"?d.value:undefined;};
const sameEntity=(entry,view)=>{if(!object(view)||!ENTITY_VIEWS.has(view))return false;
 const n=entitySnapshot(entry);
 if(entry!==view.entry||!sameDescriptor(view.wrapper,n.wrapper)||view.node!==n.node||!sameDescriptor(view.stored,n.stored)||
  !sameDescriptor(view.children,n.children)||view.proto!==n.proto||view.branch!==n.branch)return false;
 for(const key of Object.keys(view.reads))if(!sameDescriptor(view.reads[key],readEntityField(view,key)))return false;
 return true;};


const MSET=Map.prototype.set,put=(m,k,v)=>{step();MSET.call(m,k,v);};
const exact=(o,keys)=>{if(!object(o))return false;step();const p=Object.getPrototypeOf(o),names=Object.getOwnPropertyNames(o);
 return (p===Object.prototype||p===null)&&Object.getOwnPropertySymbols(o).length===0&&names.length===keys.length&&
 names.every(k=>keys.includes(k)&&own(o,k).ok);};
const scan=r=>{const known=new Set(),groups=[],rows=[],clients=new Map(),servers=new Map(),n=size(r.groups);
 if(n>L.groups)throw HALT;const it=ENTRIES.call(r.groups);
 for(let i=0;i<n;i++){const x=next(it);if(x.done)throw BAD;const key=x.value[0],entry=x.value[1],group=unwrap(entry),messages=map(mval(group,'map'));
  if(!id(key)||!messages)throw BAD;const count=size(messages);if(count>L.perGroup||rows.length+count>L.messages)throw HALT;
  groups.push({key,entry,group,messages,count});const mi=ENTRIES.call(messages);
  for(let j=0;j<count;j++){const item=next(mi);if(item.done)throw BAD;const model=entity(item.value[1]),client=mval(model,'id'),server=mval(model,'serverId'),conv=mval(model,'conversationId');
   if(!id(client)||!id(server)||conv!==key)throw BAD;
   rows.push({map:messages,key:item.value[0],entry:item.value[1],model,client,server,conv});
   put(clients,client,(get(clients,client)||0)+1);put(servers,server,(get(servers,server)||0)+1);sadd(known,server);
  }
  if(!next(mi).done||size(messages)!==count)throw BAD;
 }
 if(!next(it).done||size(r.groups)!==n)throw BAD;
 const validate=()=>{if(size(r.groups)!==n)throw BAD;
  for(const g of groups)if(get(r.groups,g.key)!==g.entry||unwrap(g.entry)!==g.group||map(mval(g.group,'map'))!==g.messages||size(g.messages)!==g.count)throw BAD;
  for(const row of rows)if(get(row.map,row.key)!==row.entry||!sameEntity(row.entry,row.model)||
   mval(row.model,'id')!==row.client||mval(row.model,'serverId')!==row.server||mval(row.model,'conversationId')!==row.conv)throw BAD;
 };
 validate();return {known,rows,clients,servers,validate};};
const candidateValid=c=>
 ((exact(c,['format','client_message_id','shop_id','sender_role','security_conversation_id','security_biz_conversation_id','wire_type','content','sequence'])&&c.format==='binary'&&
   id(c.client_message_id)&&id(c.security_conversation_id)&&c.security_conversation_id===c.security_biz_conversation_id&&c.wire_type==='text')||
  (exact(c,['format','message_id','conversation_id','shop_id','sender_role','wire_buyer_id','content','sequence'])&&c.format==='text'&&
   id(c.message_id)&&id(c.conversation_id)&&(c.wire_buyer_id===null||id(c.wire_buyer_id))))&&
 c.shop_id===cfg.shopId&&c.sender_role==='1'&&typeof c.content==='string'&&!!c.content.trim()&&c.content.length<=8000&&
 Number.isInteger(c.sequence)&&c.sequence>=1&&c.sequence<=2147483647;
const renew=()=>{if(!heldState())return false;const at=clock();if(at===null||at>=state.expires){close(at===null?'ERROR':'EXPIRED',at===null?'CDP_JOIN_CLOCK_UNVERIFIED':null);return false;}
 state.expires=at+cfg.leaseMs;return true;};
const extConversation=(d,conv)=>{if(d.state==='missing')return 0;if(d.state!=='data'||!id(d.value)||d.value!==conv)throw BAD;return 1;};
try{
 if(!['preflight','start','poll','join','stop'].includes(action)||!exact(cfg,['shopId','operatorId','ownerToken','documentEpoch','leaseMs'])||
  !id(cfg.shopId)||!id(cfg.operatorId)||!token(cfg.ownerToken)||typeof cfg.documentEpoch!=='string'||cfg.documentEpoch.length>32||!/^\d+(?:\.\d+)?$/.test(cfg.documentEpoch)||
  !Number.isInteger(cfg.leaseMs)||cfg.leaseMs<1000||cfg.leaseMs>300000){warn('CDP_JOIN_CONFIG_INVALID');return out;}
 out.document_epoch=cfg.documentEpoch;step();const rawSlot=Object.getOwnPropertyDescriptor(window,SLOT);
 if(rawSlot&&!Object.hasOwn(rawSlot,'value')){warn('CDP_JOIN_SLOT_UNOWNED');return out;}
 const slot=own(window,SLOT);if(slot.ok&&!validState(slot.value)){warn('CDP_JOIN_SLOT_UNOWNED');return out;}state=slot.ok?slot.value:null;
 if(action==='stop'){if(state&&state.token!==cfg.ownerToken){warn('CDP_JOIN_SLOT_UNOWNED');return out;}close('STOPPED');return expose();}
 if(action==='preflight'||action==='start'){
  out.document_matches=route()&&epoch()===cfg.documentEpoch;out.account_verified=account();
  if(!out.document_matches||!out.account_verified){warn('CDP_JOIN_SCOPE_UNVERIFIED');return out;}
  const r=refs(),c=cache(r);out.source_verified=!!r.groups&&!!r.conversations&&c.verified;
  if(!out.source_verified||c.busy){warn('CDP_JOIN_CACHE_NOT_READY');return out;}
  if(action==='preflight'){out.status='READY';return out;}
  if(state&&state.token===cfg.ownerToken){if(state.active&&!live())return expose();out.status=state.active?'ACTIVE':state.status;return expose();}
  if(state&&state.active){warn('CDP_JOIN_SLOT_UNOWNED');return out;}
  if(state&&shas(state.retired,cfg.ownerToken)){warn('CDP_JOIN_TOKEN_RETIRED');return out;}
  if(state&&ssize(state.retired)>=256){warn('CDP_JOIN_CAPACITY');return out;}
  const data=scan(r),after=refs(),current=cache(after);
  if(!account()||!same(r,after)||!current.verified||current.busy||!route()||epoch()!==cfg.documentEpoch){warn('CDP_JOIN_SCOPE_CHANGED');return out;}
  data.validate();const finalRefs=refs(),finalCache=cache(finalRefs);
  if(!same(r,finalRefs)||!finalCache.verified||finalCache.busy||!route()||epoch()!==cfg.documentEpoch){warn('CDP_JOIN_SCOPE_CHANGED');return out;}
  const at=clock();if(at===null)throw BAD;const retired=retiredCopy(state);
  step();const finalSlot=Object.getOwnPropertyDescriptor(window,SLOT);
  if(rawSlot===undefined?finalSlot!==undefined:!finalSlot||!Object.hasOwn(finalSlot,'value')||finalSlot.value!==rawSlot.value||
   finalSlot.writable!==rawSlot.writable||finalSlot.enumerable!==rawSlot.enumerable||finalSlot.configurable!==rawSlot.configurable){
   warn('CDP_JOIN_SLOT_UNOWNED');return out;}
  state={brand:BRAND,token:cfg.ownerToken,shop:cfg.shopId,operator:cfg.operatorId,documentEpoch:cfg.documentEpoch,refs:r,
   known:data.known,loaded_count:ssize(data.known),exclusion:true,active:true,status:'ACTIVE',busy:false,expires:at+cfg.leaseMs,retired};
  Object.defineProperty(window,SLOT,{value:state,writable:false,enumerable:false,configurable:true});out.status='STARTED';return expose();
 }
 if(!state||state.token!==cfg.ownerToken){warn('CDP_JOIN_NOT_STARTED');return out;}
 if(state.shop!==cfg.shopId||state.operator!==cfg.operatorId||state.documentEpoch!==cfg.documentEpoch){close('BLOCKED','CDP_JOIN_SCOPE_CHANGED');return expose();}
 if(!state.active){out.status=state.status;return expose();}if(!live())return expose();out.status=state.busy?'BUSY':'ACTIVE';
 if(action==='join'){
  if(!candidateValid(candidate)){close('BLOCKED','CDP_JOIN_CANDIDATE_UNVERIFIED');return expose();}
  if(state.busy){renew();return expose();}
  // The two wire formats use distinct namespaces. A binary client ID is
  // never compared to serverId, and a text official ID is never compared to id.
  const binary=candidate.format==='binary',r=state.refs,data=scan(r),
   match=binary?candidate.client_message_id:candidate.message_id,
   count=get(binary?data.clients:data.servers,match)||0;
  if(count>1)throw BAD;
  let found=null;for(const row of data.rows){step();if((binary?row.client:row.server)===match)found=row;}
  if(!found){data.validate();if(!live())return expose();out.status=state.busy?'BUSY':'PENDING';renew();return expose();}
  if(get(data.servers,found.server)!==1)throw BAD;
  const conv=binary?candidate.security_conversation_id:candidate.conversation_id;
  if(found.conv!==conv){close('BLOCKED','CDP_JOIN_IDENTITY_CONFLICT');return expose();}
  if(shas(state.known,found.server)){data.validate();if(!live())return expose();out.status=state.busy?'BUSY':'EXCLUDED';renew();return expose();}
  const ce=get(r.conversations,conv),conversation=entity(ce),cv=mval(conversation,'id'),buyer=mval(conversation,'buyerId');
  if(cv!==conv||!id(buyer)){data.validate();if(!live())return expose();out.status=state.busy?'BUSY':'PENDING';renew();return expose();}
  if(!binary&&candidate.wire_buyer_id!==null&&candidate.wire_buyer_id!==buyer)throw BAD;
  const model=found.model,content=mval(model,'content'),type=mval(model,'type'),fake=mval(model,'isFakeMessage'),ext=mval(model,'ext');
  const proof={shop:descriptor(ext,'shop_id'),role:descriptor(ext,'sender_role'),conv:descriptor(ext,'security_conversation_id'),biz:descriptor(ext,'security_biz_conversation_id')};
  if(content!==candidate.content||type!==1000||fake!==false||proof.shop.state!=='data'||proof.shop.value!==cfg.shopId||
   proof.role.state!=='data'||proof.role.value!=='1'||extConversation(proof.conv,conv)+extConversation(proof.biz,conv)<1)throw BAD;
  const validateTarget=()=>{if(get(r.conversations,conv)!==ce||!sameEntity(ce,conversation)||mval(conversation,'id')!==cv||mval(conversation,'buyerId')!==buyer||
    !sameEntity(found.entry,model)||mval(model,'id')!==found.client||mval(model,'serverId')!==found.server||mval(model,'conversationId')!==conv||
    mval(model,'content')!==content||mval(model,'type')!==type||mval(model,'isFakeMessage')!==fake||mval(model,'ext')!==ext)throw BAD;
   for(const [name,key] of [['shop','shop_id'],['role','sender_role'],['conv','security_conversation_id'],['biz','security_biz_conversation_id']])
    if(!sameDescriptor(proof[name],descriptor(ext,key)))throw BAD;};
  data.validate();validateTarget();if(!live())return expose();if(state.busy){out.status='BUSY';renew();return expose();}
  data.validate();validateTarget();
  if(ssize(state.known)>=L.known)throw HALT;
  if(!renew())return expose();
  sadd(state.known,found.server);out.event={shop_id:cfg.shopId,buyer_id:buyer,conversation_id:cv,message_id:found.server,sequence:candidate.sequence};out.status='JOINED';return expose();
 }
 renew();return expose();
}catch(e){close('ERROR',e===HALT?'CDP_JOIN_BUDGET_EXCEEDED':'CDP_JOIN_READ_UNVERIFIED');return expose();}
})
