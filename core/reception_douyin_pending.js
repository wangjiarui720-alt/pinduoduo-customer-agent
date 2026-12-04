/* Read official unanswered state and request missing history for verified conversations. */
(function(cfg,readAccount){
"use strict";
const out={schema_version:1,platform:'douyin',source:'official_pending_reply_snapshot',readonly:true,
 can_send:false,status:'UNVERIFIED',account_verified:false,document_matches:false,candidates:[],waiting_candidates:[],diagnostics:[],system_cards:[],watchdog:[],stuck:[],card_replies:[],agent_tails:[],human_replies:[],next_cursor:0,scanned_count:0,total_count:0,
 closed_conversations:[],
 skipped:{inactive:0,conversation_unverified:0,latest_unverified:0,not_buyer:0,system_tail_unverified:0,unsupported_type:0,message_unverified:0,history_unverified:0,history_limit:0,message_ambiguous:0}};
const L={ops:300000,cacheEntries:1000000,messages:16384,pageMessages:8192,perGroup:4096,candidates:32,symbols:8};
const extended=cfg!==null&&typeof cfg==='object'&&cfg.diagnosticsVersion===1;
const observeClosed=extended&&cfg.observeClosed===true;
const expose=()=>{if(observeClosed)return out;
 const {closed_conversations,...earlier}=out;
 if(extended)return earlier;
 const {total_count,skipped,system_cards,watchdog,stuck,card_replies,agent_tails,human_replies,waiting_candidates,...legacy}=earlier;
 legacy.diagnostics=out.diagnostics.filter(code=>['PENDING_ACCOUNT_UNVERIFIED','PENDING_CACHE_NOT_READY',
  'PENDING_LATEST_UNVERIFIED','PENDING_BATCH_LIMIT','PENDING_BUDGET_EXCEEDED','PENDING_STATE_CHANGED'].includes(code));return legacy;};
const HAS=Map.prototype.has,GET=Map.prototype.get,ENTRIES=Map.prototype.entries,
 SIZE=Object.getOwnPropertyDescriptor(Map.prototype,'size').get,NEXT=Object.getPrototypeOf(ENTRIES.call(new Map())).next;
const HALT={},BAD={};let operations=0;
const warn=c=>{if(!out.diagnostics.includes(c))out.diagnostics.push(c);};
const skip=(key,code)=>{out.skipped[key]++;if(code)warn(code);};
const skipMessage=reason=>{
 skip('message_unverified','PENDING_MESSAGE_UNVERIFIED');
 if(extended&&cfg.messageEvidenceDetails===true)warn(reason);
};
// An unrecognized role-4 tail blocks the whole conversation. Record only the
// platform template identity (scene/template names, or a bounded head of the
// platform-generated text) so the whitelist can grow from observation; the
// customer never appears here because role-4 bodies are platform strings.
const systemCard=(ext,content)=>{
 if(!extended||out.system_cards.length>=4)return;step();
 let row=null;
 if(content==='【卡片消息】'&&own(ext,'type')==='template_card'){
  row={t:'card',scene:'',tpl:''};
  const raw=own(ext,'card_header');
  if(typeof raw==='string'&&raw.length<=4096){try{const h=JSON.parse(raw);
   if(object(h)&&!Array.isArray(h)){const s=own(h,'cardSourceScene'),p=own(h,'templateType');
    row.scene=typeof s==='string'?s.slice(0,64):'';row.tpl=typeof p==='string'?p.slice(0,64):'';}}catch(_){}}}
 else row={t:'text',head:typeof content==='string'?content.slice(0,24):''};
 const key=JSON.stringify(row);
 if(!out.system_cards.some(c=>JSON.stringify(c)===key))out.system_cards.push(row);};
// 超时未回复巡查：买家消息确实存在、平台也计入回复率，但本扫描器无法
// 作为候选的会话（图片/未核验消息/平台卡封尾）。只记录消息形态
// （角色/类型；内容头仅限平台文案——role-4 或完全缺角色的系统文本，
// 买家恒为 role-1、客服恒为 role-2，与 systemCard 同纪律：买家内容
// 一个字都不出页面）。同一会话只记一次。
const watch=(conv,message,headline='')=>{
 if(!extended||out.watchdog.length>=8)return;step();
 const ext=field(message,'ext')||{},role=own(ext,'sender_role'),content=field(message,'content');
 // m=锚点消息 id（serverId 优先，本地 id 兜底）：人工介入弹窗「点击直达
 // 会话」的数据前提——UI 据此构造聚焦请求直达单个会话，无需人工在平台
 // 会话列表里定位客户。
 const row={c:typeof conv==='string'?conv.slice(0,12):'',
  r:String(role||'').slice(0,4),t:String(field(message,'type')??'').slice(0,8),
  h:headline||((role==='4'||role==null)&&typeof content==='string'?content.slice(0,16):''),
  m:String(field(message,'serverId')||field(message,'id')||'').slice(0,24)};
 if(!out.watchdog.some(w=>w.c===row.c))out.watchdog.push(row);};
// 平台侧积压铁证：被 closed/chattingWithOther 跳过、但尾部仍是买家消息
// （平台可见未回）的会话。只记标记，不记任何内容。
const stuck=(conv,kind)=>{
 if(!extended||out.stuck.length>=16)return;step();
 const row={c:typeof conv==='string'?conv.slice(0,12):'',s:kind==='chatting'?'chatting':'closed'};
 if(!out.stuck.some(w=>w.c===row.c))out.stuck.push(row);};
const object=o=>o!==null&&typeof o==='object',step=()=>{if(++operations>L.ops)throw HALT;};
// 2026-11-14 买家商品卡判定：card_header JSON 含商品标识才视为买家咨询卡。
// 只做存在性判定（≤4096 JSON 解析一次），不在此提取文本——摘要由聚焦读取
// 器导出，扫描器只负责放行/排除。
const cardHasGoodsPayload=ext=>{
 if(!object(ext)||own(ext,'type')!=='template_card')return false;
 const raw=own(ext,'card_header');
 if(typeof raw!=='string'||!raw.length||raw.length>4096)return false;
 let header;try{header=JSON.parse(raw);}catch(_){return false;}
 if(!object(header)||Array.isArray(header))return false;
 const text=raw.toLowerCase();
 return text.includes('goodsid')||text.includes('goods_id')||text.includes('商品id')
  ||text.includes('goodsname')||text.includes('goods_name')||text.includes('productid');};
const rawDesc=(o,k)=>{step();return object(o)?Object.getOwnPropertyDescriptor(o,k):undefined;};
const desc=(o,k)=>{const d=rawDesc(o,k);return d&&Object.hasOwn(d,'value')?d:undefined;};
const own=(o,k)=>{const d=desc(o,k);return d?d.value:undefined;};
const path=(o,keys)=>{for(const k of keys)o=own(o,k);return o;};
const id=v=>typeof v==='string'&&v.length>0&&v.length<=256&&v===v.trim()&&!/[\x00-\x1f\x7f]/.test(v)&&!/^(0|-1|null|undefined|unknown|none)$/i.test(v);
const has=(m,k)=>{step();return HAS.call(m,k);},get=(m,k)=>{step();return GET.call(m,k);};
const size=m=>{step();const n=SIZE.call(m);if(!Number.isSafeInteger(n)||n<0||n>1000000)throw BAD;return n;};
const next=it=>{step();return NEXT.call(it);};
const admin=model=>{if(!object(model))return;step();const syms=Object.getOwnPropertySymbols(model);if(syms.length>L.symbols)throw HALT;
 const keys=syms.filter(k=>/mobx/i.test(Symbol.prototype.toString.call(k)));if(keys.length!==1)return;
 const a=path(model,[keys[0],'values_']);try{has(a,null);return a;}catch(e){if(e===HALT)throw e;}};
const node=entry=>own(entry,'value_'),stored=entry=>own(node(entry),'storedValue');
const field=(model,key)=>{const a=admin(model);return a&&has(a,key)?stored(get(a,key)):undefined;};
// Hydrated official messages may leave sender empty while retaining the scoped
// security identity. Never override a nonempty conflicting or missing sender.
const buyerMatches=(message,ext,buyer)=>{const sender=field(message,'sender');
 return sender===buyer||(sender===''&&own(ext,'security_sender_id')===buyer);};
const knownNotice=m=>{
 const text=field(m,'content'),ext=field(m,'ext');
 if(field(m,'type')!==1000)return false;
 const role=own(ext,'sender_role'),kind=own(ext,'type'),conv=field(m,'conversationId');
 // Only observed non-answer templates. A generic robot answer is never skipped.
 const scoped=()=>{const a=own(ext,'security_conversation_id'),b=own(ext,'security_biz_conversation_id');
  return own(ext,'shop_id')===cfg.shopId&&(a===conv||b===conv)&&
   (a===undefined||a===conv)&&(b===undefined||b===conv);};
 if(text==='[用户正在查看订单]'&&role===''&&kind==='user_enter_from_order'&&
  own(ext,'s:do_not_increase_unread')==='true'&&own(ext,'displayType')==='0')return scoped();
 // Symmetric goods-page browse notice (user_enter_from_goods). Same role-empty,
 // no-unread, displayType 0 shape as the order notice; without this the tail
 // walk stops on the browse card and never reaches the buyer's real question.
 if(text==='[用户正在查看商品]'&&role===''&&kind==='user_enter_from_goods'&&
  own(ext,'s:do_not_increase_unread')==='true'&&own(ext,'displayType')==='0')return scoped();
 if(role==='3'&&own(ext,'is_allocated_event')==='1'){
  if(kind==='allocated_service'&&own(ext,'displayType')==='1'&&
   ['1','4'].includes(own(ext,'im_sender_role')))return scoped();
  if(kind==='text'&&own(ext,'auto_welcome_tag')==='1'&&own(ext,'im_sender_role')==='2'&&
   own(ext,'houston_unread_type')==='0'&&own(ext,'ticktock_ignore')==='true')return scoped();
 }
 if(role!=='4')return false;
 // 2026-11-11 实测：平台同款卡出现全角括号变体（【邀请下单卡片】），
 // 半角白名单曾把 KAYGUM 的会话封在尾部。
 if(typeof text==='string'&&/^[\[【][^[\]【】]{1,14}卡片[\]】]$/.test(text))return true;
 if(text==='[用户正在浏览订单卡片]'||typeof text==='string'&&(text.startsWith('当前会话长时间未回复')||
  /^(?:消费者|用户)正在(?:查看|浏览)了?(?:商品|订单)/.test(text)||
  /^因买家.{0,24}系统自动同意/.test(text)||/^同意退款|退款成功/.test(text))||
  text==='当前会话已长时间未回复，若后续仍未回复，平台可能主动介入处理。')return true;
 if(text!=='【卡片消息】'||own(ext,'type')!=='template_card'||own(ext,'im_sender_role')!=='4'||
  own(ext,'systemHint')!=='1'||own(ext,'houston_unread_type')!=='0')return false;
 const raw=own(ext,'card_header');if(typeof raw!=='string'||!raw.length||raw.length>4096)return false;
 let header;try{header=JSON.parse(raw);}catch(_){return false;}
 if(!object(header)||Array.isArray(header))return false;
 const scene=own(header,'cardSourceScene'),tpl=own(header,'templateType');
 if(scene==='privilege_card_freight_guarantee_new'&&tpl==='pigeon_guarantee_card')
  return own(header,'cardEntityType')==='plan_button_dynamic';
 // 2026-11-11 实测：售后/平台协助提示卡（pigeon_system_card）也是事件通知，
 // 不得封住下方的买家消息。
 return scene==='assist_solution_warning_tip'&&tpl==='pigeon_system_card';
};
const nativeMap=value=>{try{has(value,null);return value;}catch(e){if(e===HALT)throw e;}
 const b=own(value,'data_');try{has(b,null);return b;}catch(e){if(e===HALT)throw e;}};
// 飞鸽 MobX6 computed 字段经 .get() 读取：unClosedConversations / top2WaitingConversations
// 是「待回复/未关闭」会话列表的权威来源，与 conversationMap（当前 tab 已加载会话）互补。
// 字段缺失 / 非 computed（旧页面或 MobX5 harness）时返回 undefined，不抛异常。
const computedArray=(model,key)=>{const a=admin(model);if(!a||!has(a,key))return;
 const entry=get(a,key);if(!entry||typeof entry.get!=='function')return;
 try{const v=entry.get();return Array.isArray(v)?v:undefined;}catch(e){return;}};
// 与 sessionSignal 同构，但直接读会话 model（computed 列表元素即 storedValue，非 MST 节点）。
const modelSignal=model=>{
 if(field(model,'closed')===true||field(model,'chattingWithOther')===true)return false;
 const unread=field(model,'unreadCount');
 if(typeof unread==='number'&&Number.isFinite(unread)&&unread>0)return true;
 const cd=field(model,'countdownTime');
 return typeof cd==='number'&&Number.isFinite(cd)&&cd>0&&cd<Date.now();};
// Views read actual ObjectNodes, including lazy current children, never snapshots.
const entity=entry=>{const n=node(entry),s=desc(n,'storedValue'),c=desc(n,'_childNodes');
 return {entry,n,s,c,model:s&&object(s.value)?s.value:undefined};};
const efield=(e,key)=>{if(e.model)return field(e.model,key);
 if(e.s&&e.s.value===undefined&&e.c&&object(e.c.value))return own(own(e.c.value,key),'storedValue');};
const stableEntity=e=>node(e.entry)===e.n&&own(e.n,'storedValue')===(e.s&&e.s.value)&&own(e.n,'_childNodes')===(e.c&&e.c.value);
// Only a clean, already computed native value is inspected. Never invoke lastMessage.
const latest=model=>{const a=admin(model);if(!a||!has(a,'lastMessage'))return;
 const item=get(a,'lastMessage'),v=desc(item,'value_'),deps=desc(item,'dependenciesState_'),busy=desc(item,'isComputing_');
 if(!v||!object(v.value)||!deps||deps.value!==0||!busy||busy.value!==false)return;
 return {a,item,model:v.value,stable:()=>admin(model)===a&&get(a,'lastMessage')===item&&
  own(item,'value_')===v.value&&own(item,'dependenciesState_')===0&&own(item,'isComputing_')===false};};
let blFail='';
// 对象身份在水合/重取后会更换实例（实测 'anchor' 卡死 5 小时的根因）：
// 预览锚点与数组元素一律按 会话ID+服务端ID 匹配，不按 === 。
const msgKey=m=>{if(!object(m))return '';const c=field(m,'conversationId'),s=field(m,'serverId');
 return typeof c==='string'&&typeof s==='string'?c+'\u0000'+s:'';};
const businessLatest=(conversation,group,conv)=>{
 blFail='';
 const last=latest(conversation);if(!last){blFail='preview';return;}
 // 无角色（''/null/undefined）纯文本是平台事件文本（如"服务态度预警"，
 // 实测曾把会话封在 message_unverified 里数小时）：记入 system_cards
 // （头 16 字，平台文案同纪律）并在走查中跳过。买家恒 role-1、客服恒
 // role-2，缺角色即平台文本。
 const notice=m=>{
  if(field(m,'conversationId')!==conv||!id(field(m,'serverId'))||field(m,'isFakeMessage')!==false)return false;
  if(knownNotice(m))return true;
  const ext=field(m,'ext')||{},role=own(ext,'sender_role'),content=field(m,'content');
  // Browse 通知（订单/商品页浏览）带 ext.type 形态标记但 scope 校验失败：
  // shop_id / conversation / do_not_increase_unread 任一被篡改或缺失都
  // 说明该尾不可信——绝不能借「无角色平台文本」通道跳过（unknown-scope
  // 规格）。服务态度预警等无形态标记的纯文本仍走下方解封。
  const kindTag=own(ext,'type');
  if(kindTag==='user_enter_from_order'||kindTag==='user_enter_from_goods')return false;
  if((role==null||role==='')&&field(m,'type')===1000&&typeof content==='string'&&content){
   systemCard(ext,content);return true;}
  return false;};
 if(!notice(last.model)){
   const a=admin(group);let buyerId='',buyerModel=null;
   if(a&&has(a,'sortedMessages')){
     const item=get(a,'sortedMessages'),data=own(item,'value_');
     const anchorKey=msgKey(last.model);
     if(own(item,'dependenciesState_')!==0||own(item,'isComputing_')!==false||
      !Array.isArray(data)||!data.length||!anchorKey||msgKey(own(data,String(data.length-1)))!==anchorKey){blFail='tail';return;}
     // 客服尾（role-2 → agent_tails）与系统卡尾（role-4 → card_replies）
     // 都需要向上找最后一条买家消息作聚焦锚点；买家尾（role-1）直接成为
     // 候选，无需 buyerId。
     const tailRole=own(field(last.model,'ext')||{},'sender_role');
     // role-3 平台预警卡尾（type=1005）同样需要买家锚点：card_replies 收
     // 尾候选的 message_id 必须能被快照定位（快照只认最后买家消息）。
     if(tailRole==='2'||tailRole==='4'||tailRole==='3'){
      for(let j=data.length-1;j>=0;j--){
       const mm=own(data,String(j));
       if(object(mm)&&own(field(mm,'ext')||{},'sender_role')==='1'&&id(field(mm,'serverId'))){
        buyerId=field(mm,'serverId');buyerModel=mm;break;}
      }
     }
   }
   return {model:last.model,buyerId,buyerModel,stable:last.stable};
 }
 const a=admin(group);if(!a||!has(a,'sortedMessages')){blFail='nogroup';return;}
 const item=get(a,'sortedMessages'),data=own(item,'value_');
 if(own(item,'dependenciesState_')!==0||own(item,'isComputing_')!==false||
  !Array.isArray(data)||!data.length){blFail='busy';return;}
 if(data.length>1000){blFail='big';return;}
 const n=data.length,skipped=[];let index=n-1;
 while(index>=0&&notice(own(data,String(index))))skipped.push([index,own(data,String(index--))]);
 // The list preview may point to an earlier notification in the same tail.
 // It must occur at least once inside the fully verified ignored suffix;
 // duplicates (the platform may insert the same notice twice) previously
 // stranded the whole conversation behind latest_unverified forever. The
 // stability closure still pins every skipped position to the same model.
 // 预览锚点可能指向比真正尾部更早的通知（尾部还有后到的消息）。此时
// 走查落点仍是最后一条业务消息，读取是安全的——锚点失配只记原因码
// （blFail），不再一票否决整条会话（'anchor' 曾卡死会话 5+ 小时）。
blFail=msgKey(last.model)&&skipped.some(([,m])=>msgKey(m)===msgKey(last.model))?blFail:'anchor';
 // MobX 快照偶发空洞（data 数组该下标缺失/为通知）：向上回退找第一个
 // 可用的业务消息对象；'walk' 曾把会话永久排除在候选之外而积压。
 let m=own(data,String(index));
 while(index>=0&&(!object(m)||notice(m))){index--;m=own(data,String(index));}
 if(!object(m)){blFail='walk';return;}
 // 系统卡尾时向上找最后一条买家消息，作为收尾聚焦锚点：pending 候选的
 // message_id 必须能被快照定位为「最后 inbound 买家消息」，系统卡 serverId
 // 无法作为该锚点（快照只会把最后买家消息当作 message_id）。
 let buyerId='',buyerModel=null;
 for(let j=index;j>=0;j--){
  const mm=own(data,String(j));
  if(object(mm)&&own(field(mm,'ext')||{},'sender_role')==='1'&&id(field(mm,'serverId'))){
   buyerId=field(mm,'serverId');buyerModel=mm;break;}
 }
 return {model:m,buyerId,buyerModel,stable:()=>last.stable()&&admin(group)===a&&get(a,'sortedMessages')===item&&
  own(item,'value_')===data&&own(item,'dependenciesState_')===0&&own(item,'isComputing_')===false&&data.length===n&&
  own(data,String(index))===m&&skipped.every(([i,x])=>own(data,String(i))===x&&notice(x))};
};
const route=()=>location.protocol==='https:'&&location.hostname==='im.jinritemai.com'&&(!location.port||location.port==='443')&&
 location.pathname.replace(/\/$/,'')==='/pc_seller_v2/main/workspace';
// 2026-11-26 会话级信号授权（用户权威标准）：平台提示（未读红点/回复倒
// 计时过期）才是完成标准——信号出现且会话开放时，即使尾部是商家自动回
// 复尾（欢迎语/机器人代答，agent_tails 原判定）或平台系统卡尾，也必须拉
// 起会话理解并回复。closed/chattingWithOther 的会话平台禁止发送，不授
// 权（signalClosed 契约）。
const sessionSignal=conversation=>{
 if(efield(conversation,'closed')===true||efield(conversation,'chattingWithOther')===true)return false;
 const unread=efield(conversation,'unreadCount');
 if(typeof unread==='number'&&Number.isFinite(unread)&&unread>0)return true;
 const cd=efield(conversation,'countdownTime');
 return typeof cd==='number'&&Number.isFinite(cd)&&cd>0&&cd<Date.now();};
const needsSenderReview=(message,ext,conversation,conv)=>{
 if(field(message,'sender')!==''||rawDesc(ext,'security_sender_id')||
    own(ext,'type')!=='text'||own(ext,'shop_id')!==cfg.shopId||!sessionSignal(conversation))return false;
 const imRole=rawDesc(ext,'im_sender_role');
 if(imRole&&(!Object.hasOwn(imRole,'value')||imRole.value!=='1'))return false;
 const scopes=[rawDesc(ext,'security_conversation_id'),rawDesc(ext,'security_biz_conversation_id')].filter(Boolean);
 return scopes.length>0&&scopes.every(d=>Object.hasOwn(d,'value')&&d.value===conv);};
// 信号授权候选的锚点升级：只接受可验证的买家消息形态（完整校验链在主
// 循环兜底）；锚点不可用时维持原判定（收尾候选/跳过）。
const buyerAnchor=(last,conv)=>{
 const m=last&&last.buyerModel;
 if(!object(m))return null;
 const ext=field(m,'ext');
 if(own(ext,'sender_role')!=='1'||field(m,'conversationId')!==conv||
  field(m,'type')!==1000||!id(field(m,'serverId'))||field(m,'isFakeMessage')!==false)return null;
 return m;};
const refs=()=>{const ctx=path(window,['__monaGlobalStore','data','initContextData']),root=path(ctx,['Store','instance']),info=field(root,'conversationsInfo');
 const groupModel=field(info,'messagesByConversationId');
 return {root,info,im:own(ctx,'im'),conversations:nativeMap(field(info,'conversationMap')),groups:nativeMap(groupModel),groupModel,
  unclosed:computedArray(info,'unClosedConversations'),waiting:computedArray(info,'top2WaitingConversations')};};
const same=(a,b)=>['root','info','conversations','groups','groupModel'].every(k=>a[k]===b[k]);
const initialized=r=>field(r.info,'isInitPulling')===false&&field(r.info,'isPullingConversations')===false;
const historyReader=im=>{
 const name='pullMessagesByConversationId';
 try{
  if(!object(im)||rawDesc(im,name))return;
  const method=own(Object.getPrototypeOf(im),name);
  if(typeof method==='function'&&Object.getOwnPropertyDescriptor(method,'length')?.value===1)return method;
 }catch(e){if(e===HALT)throw e;}
};
const account=()=>{const a=readAccount(),identity=own(a,'identity'),d=own(a,'account_diagnostics');
 return own(a,'schema_version')===1&&own(a,'platform')==='douyin'&&own(a,'account_identity_verified')===true&&Array.isArray(d)&&d.length===0&&
  own(identity,'shop_id')===cfg.shopId&&own(identity,'operator_id')===cfg.operatorId;};
try{
 if(!object(cfg)||!id(cfg.shopId)||!id(cfg.operatorId)||typeof cfg.documentEpoch!=='string'||
  !/^\d+(?:\.\d+)?$/.test(cfg.documentEpoch)||typeof readAccount!=='function'||
  !Number.isSafeInteger(cfg.cursor)||cfg.cursor<0||cfg.cursor>=(extended?L.cacheEntries:256))throw BAD;
 const historyOffset=cfg.historyOffset;
 if(historyOffset!==undefined&&(!Number.isSafeInteger(historyOffset)||historyOffset<0))throw BAD;
 const historyEnabled=extended&&historyOffset!==undefined;
 out.document_matches=route()&&String(performance.timeOrigin)===cfg.documentEpoch;
 out.account_verified=account();if(!out.document_matches||!out.account_verified){warn('PENDING_ACCOUNT_UNVERIFIED');return expose();}
 const r=refs();if(!r.conversations||!initialized(r)){warn('PENDING_CACHE_NOT_READY');return expose();}
 const count=size(r.conversations);
 // An initialized empty conversation map may have no hydrated message groups.
 // Keep this result scoped to the loaded page and recheck its identity below.
 if(!r.groups&&(count!==0||(r.groupModel!==undefined&&r.groupModel!==null))){
  warn('PENDING_CACHE_NOT_READY');return expose();}
 const nGroups=r.groups?size(r.groups):0;out.total_count=count;
 if(!extended&&(count>256||nGroups>256))throw HALT;
 const start=count?cfg.cursor%count:0,batch=Math.min(L.candidates,count-start),iterator=ENTRIES.call(r.conversations),checks=[],history=[];let examined=0;
 // A native Map has no indexed seek. Bound this separate, field-free walk by
 // its validated size; only this page's <=32 entries consume the proof budget.
 // No getter, message body, selection, or page-persistent cursor is touched.
 for(let i=0;i<start;i++)if(NEXT.call(iterator).done)throw BAD;
 for(let i=0;i<batch;i++){
  const item=next(iterator);if(item.done)throw BAD;
  out.scanned_count++;
  const conv=item.value[0],ce=item.value[1],conversation=entity(ce),model=conversation.model;
  if(!id(conv)||efield(conversation,'id')!==conv||!model){skip('conversation_unverified','PENDING_CONVERSATION_UNVERIFIED');continue;}
  const buyer=efield(conversation,'buyerId');
  if(!id(buyer)){skip('conversation_unverified','PENDING_CONVERSATION_UNVERIFIED');continue;}
   const closed=efield(conversation,'closed')===true;
   if(closed||efield(conversation,'chattingWithOther')===true){
    if(observeClosed&&closed){
     const stillClosed=()=>get(r.conversations,conv)===ce&&stableEntity(conversation)&&
       efield(conversation,'id')===conv&&efield(conversation,'closed')===true;
     if(!stillClosed())throw BAD;
     checks.push(stillClosed);
     out.closed_conversations.push(conv);
    }
   // 平台超时关闭/他人接待的会话也会出现在"当前会话"列表里并被计入
   // 回复率。只记录"尾部仍是买家消息"（=平台可见未回）的这类会话的
   // 标记，为积压排查提供铁证；身份之外零内容。
   const _ge=get(r.groups,conv),_group=stored(_ge),_last=_group?businessLatest(model,_group,conv):null;
   const _m=_last?_last.model:null;
   if(_m&&own(field(_m,'ext'),'sender_role')==='1')
     stuck(conv,closed?'closed':'chatting');
   skip('inactive');continue;}
  const pulling=efield(conversation,'isPullingHistoryMessage');
  if(efield(conversation,'closed')!==false||efield(conversation,'chattingWithOther')!==false||
   (pulling!==false&&pulling!==true)){skip('conversation_unverified','PENDING_CONVERSATION_UNVERIFIED');continue;}
  if(pulling===true){
   if(historyEnabled)skip('history_unverified','PENDING_HISTORY_LOADING');
   else skip('conversation_unverified','PENDING_CONVERSATION_UNVERIFIED');
   continue;
  }
  const ge=get(r.groups,conv),group=stored(ge);
  const messages=group?nativeMap(field(group,'map')):undefined;
  const messageCount=messages?size(messages):0,emptyHistory=messages&&messageCount===0;
  if(!group||emptyHistory){
   if(historyEnabled&&(ge===undefined||emptyHistory)&&sessionSignal(conversation))history.push({conv,stillMissing:()=>
    get(r.conversations,conv)===ce&&stableEntity(conversation)&&efield(conversation,'id')===conv&&
    efield(conversation,'buyerId')===buyer&&efield(conversation,'closed')===false&&
    efield(conversation,'chattingWithOther')===false&&efield(conversation,'isPullingHistoryMessage')===false&&
    sessionSignal(conversation)&&get(r.groups,conv)===ge&&(!emptyHistory||
     (stored(ge)===group&&nativeMap(field(group,'map'))===messages&&size(messages)===0))});
   skip('history_unverified','PENDING_HISTORY_UNVERIFIED');continue;
  }
  if(extended&&messageCount<=L.perGroup&&examined+messageCount>L.pageMessages){
   // Let the next page start at this conversation. A heavy prefix should
   // neither exhaust the proof budget nor hide later conversations.
   out.scanned_count--;break;
  }
  const last=businessLatest(model,group,conv);
  if(!last){
   // 尾部分析失败的原因码直接进巡查行（r='walk'，t=原因）——"服务态度
   // 预警"类会话曾因此永不成为候选而无法定位。reason 无客户内容。
   if(extended&&blFail&&out.watchdog.length<8){const row={c:typeof conv==='string'?conv.slice(0,12):'',
    r:'walk',t:blFail.slice(0,8),h:''};
    if(!out.watchdog.some(w=>w.c===row.c))out.watchdog.push(row);}
   skip('latest_unverified','PENDING_LATEST_UNVERIFIED');continue;}
  // 2026-11-26 会话级信号授权：信号成立且存在可验证买家锚点时，候选锚点
  // 从尾消息（欢迎语/系统卡）升级为最后一条买家消息——交聚焦读取器理解
  // 全部上下文并生成回复，而不是收尾语/跳过。
  const anchorModel=sessionSignal(conversation)?buyerAnchor(last,conv):null;
  const message=anchorModel||last.model,server=field(message,'serverId'),client=field(message,'id'),conversationId=field(message,'conversationId'),
   content=field(message,'content'),ext=field(message,'ext');
  if(own(ext,'sender_role')==='2'){
   // 客服尾（已回复，买家未再发消息）：主动收尾候选，消除飞鸽面板把
   // 「长时间无新回复」计入待回复的口径差。message_id 指向最后一条买家
   // 消息（聚焦锚点）。收尾语发出后尾部文本变为 signoff_text，下次扫描
   // 文本判断跳过，天然去重；超时判定（连续 N 轮）由 Python 层计数完成。
   if(extended&&out.agent_tails.length<8&&id(last.buyerId)){
    const tailText=field(message,'content');
    const signoff=typeof cfg.signoff_text==='string'?cfg.signoff_text.trim():'';
    if(typeof tailText==='string'&&tailText.trim()!==''&&tailText.trim()!==signoff){
     const row={conversation_id:conv,buyer_id:buyer,message_id:last.buyerId};
     if(!out.agent_tails.some(r=>r.conversation_id===conv))out.agent_tails.push(row);}
   }
   // 2026-11-14 人工回复采集：客服尾消息输出 serverId+文本，Python 侧
   // 凭 AI 发送占位判别人工/AI 后入库 chat_records——人工介入的回复进
   // 入学习闭环（此前只有 AI 自己的回复被学习）。AI 回复与收尾语的
   // serverId 在平台确认送达时已占位，天然被排除，无需文本比对。
   if(extended&&out.human_replies.length<16){
    const humanServer=field(message,'serverId');
    const humanText=field(message,'content');
    if(id(humanServer)&&typeof humanText==='string'&&humanText.trim()!==''){
     const humanRow={conversation_id:conv,message_id:String(humanServer),content:humanText.trim()};
     if(!out.human_replies.some(r=>r.message_id===humanRow.message_id))out.human_replies.push(humanRow);}
   }
   skip('not_buyer');continue;}
  if(own(ext,'sender_role')==='4'){
   // 系统卡尾会话：飞鸽把「平台卡结尾」也计入回复率考核，但扫描器不能把
   // 系统卡当候选（AI 无法生成有意义回复）。输出会话级收尾候选，交给上层
   // 用轻量收尾语兜底——保证每个会话的最后一条是客服发出。同一会话只记一次。
   systemCard(ext,content);watch(conv,message);
   // 浏览类通知（买家主动查看商品/订单）代表买家行为而非待回复，不收尾；
   // 其余系统卡尾（售后小助手自动同意、平台超时警告等）飞鸽计入回复率
   // 考核，输出收尾候选让客服成为最后一条。无买家锚点（纯通知会话）
   // 同样不收尾。
   let browse=false;
   if(typeof content==='string'&&/^(?:消费者|用户)(?:正在|刚刚)(?:查看|浏览)了?(?:商品|订单)/.test(content))browse=true;
   else if(content==='【卡片消息】'&&own(ext,'type')==='template_card'){
    const raw=own(ext,'card_header');
    if(typeof raw==='string'&&raw.length<=4096){try{const h=JSON.parse(raw);
     browse=object(h)&&own(h,'cardSourceScene')==='product_browse_other';}catch(_){}}}
   if(extended&&out.card_replies.length<8&&!browse&&id(last.buyerId)){
    const row={conversation_id:conv,buyer_id:buyer,message_id:last.buyerId};
    if(!out.card_replies.some(r=>r.conversation_id===conv))out.card_replies.push(row);}
   skip('system_tail_unverified','PENDING_SYSTEM_TAIL_UNVERIFIED');continue;}
  if(own(ext,'sender_role')!=='1'){
   // role-3 平台预警卡（服务态度预警 type=1005）封尾：平台把会话计入
   // 回复率考核，但预警卡盖住买家消息尾——会话此前永不成为候选而积压
   // （实测 81 分钟/1 小时未回，越积压越预警）。与 role-4 同构：有买家
   // 锚点时输出收尾候选（固定文案客服成为最后一条），AI 不对系统卡生
   // 成内容；其余 role-3/缺角色形态保持排除。
   if(own(ext,'sender_role')==='3'&&String(field(message,'type')??'')==='1005'
      &&extended&&out.card_replies.length<8&&id(last.buyerId)){
    const row={conversation_id:conv,buyer_id:buyer,message_id:last.buyerId};
    if(!out.card_replies.some(r=>r.conversation_id===conv))out.card_replies.push(row);}
   watch(conv,message);skipMessage('PENDING_MESSAGE_ROLE_UNVERIFIED');continue;}
  if(field(message,'type')!==1000){watch(conv,message);skip('unsupported_type','PENDING_UNSUPPORTED_TYPE');continue;}
  // 2026-11-14 买家商品卡语义提取：content 只有平台占位「【卡片消息】」，
  // 结构化信息在 ext.card_header（≤4096 JSON）。仅当 payload 携带商品标识
  // （goodsId/商品ID/goodsName）才放行到下方完整校验链产出候选——AI 按
  // 聚焦读取器提取的摘要作答；服务卡/系统卡等其余形态保持排除，只进
  // watchdog 由人工处理。
  if(content==='【卡片消息】'&&!cardHasGoodsPayload(ext)){
   watch(conv,message);skip('unsupported_type','PENDING_UNSUPPORTED_TYPE');continue;}
  let reason='';
  if(!id(server)||!id(client))reason='PENDING_MESSAGE_ID_UNVERIFIED';
  else if(conversationId!==conv)reason='PENDING_MESSAGE_SCOPE_UNVERIFIED';
  else if(field(message,'isFakeMessage')!==false)reason='PENDING_MESSAGE_STATE_UNVERIFIED';
  else if(!buyerMatches(message,ext,buyer)){
   reason='PENDING_MESSAGE_SENDER_UNVERIFIED';
   // Keep platform-marked conversations visible for human review without
   // using shop/conversation scope as the missing sender proof.
   if(extended&&cfg.messageEvidenceDetails===true&&needsSenderReview(message,ext,conversation,conv))
    watch(conv,message,'买家身份待核验');
  }
  else if(typeof content!=='string'||!content.trim()||content.length>8000)reason='PENDING_MESSAGE_BODY_UNVERIFIED';
  else if(own(ext,'shop_id')!==cfg.shopId)reason='PENDING_MESSAGE_SCOPE_UNVERIFIED';
  if(reason){skipMessage(reason);continue;}
  const security=desc(ext,'security_conversation_id'),biz=desc(ext,'security_biz_conversation_id');
  // Official pages may supply only the business namespace. Missing is allowed;
  // an accessor, undefined value or conflicting present namespace is not.
  const securityRaw=rawDesc(ext,'security_conversation_id'),
   bizRaw=rawDesc(ext,'security_biz_conversation_id');
  if((securityRaw&&(!security||security.value!==conv))||(bizRaw&&(!biz||biz.value!==conv))||
   // 历史买家消息可能两个 security 命名空间都缺失（实测馨之蔓等店的较早消息）；
   // 此时回退到第228行已强制校验的 model 层 conversationId 作为归属证据，不再误判。
   (!security&&!biz&&conversationId!==conv)){
   watch(conv,message);skipMessage('PENDING_MESSAGE_SCOPE_UNVERIFIED');continue;}
  if(!messages){skip('history_unverified','PENDING_HISTORY_UNVERIFIED');continue;}
  const n=messageCount;if(n>L.perGroup||examined+n>L.messages){if(!extended)throw HALT;
   skip('history_limit','PENDING_HISTORY_LIMIT');continue;}examined+=n;
  const mi=ENTRIES.call(messages);let matches=0,clientMatches=0,held;
  for(let j=0;j<n;j++){const current=next(mi);if(current.done)throw BAD;const e=entity(current.value[1]);
   if(efield(e,'id')===client)clientMatches++;
   if(efield(e,'serverId')===server){matches++;held={key:current.value[0],e};
    // 消息实体与 sortedMessages 数组元素在水合后可能是不同实例：
    // 身份按 会话ID+客户端ID+服务端ID 字段判定，不做对象全等。
    if(efield(e,'id')!==client||efield(e,'conversationId')!==conv)throw BAD;}}
  if(!next(mi).done||size(messages)!==n)throw BAD;if(matches!==1||clientMatches!==1){skip('message_ambiguous','PENDING_MESSAGE_AMBIGUOUS');continue;}
  const check=()=>get(r.conversations,conv)===ce&&stableEntity(conversation)&&efield(conversation,'id')===conv&&
   efield(conversation,'buyerId')===buyer&&efield(conversation,'closed')===false&&efield(conversation,'chattingWithOther')===false&&
   efield(conversation,'isPullingHistoryMessage')===false&&last.stable()&&get(r.groups,conv)===ge&&stored(ge)===group&&
   nativeMap(field(group,'map'))===messages&&size(messages)===n&&get(messages,held.key)===held.e.entry&&stableEntity(held.e)&&
   field(message,'serverId')===server&&field(message,'id')===client&&field(message,'conversationId')===conv&&buyerMatches(message,ext,buyer)&&
   field(message,'content')===content&&field(message,'type')===1000&&field(message,'isFakeMessage')===false&&field(message,'ext')===ext&&
   own(ext,'sender_role')==='1'&&own(ext,'shop_id')===cfg.shopId&&
   (security?own(ext,'security_conversation_id')===conv:rawDesc(ext,'security_conversation_id')===undefined)&&
   (biz?own(ext,'security_biz_conversation_id')===conv:rawDesc(ext,'security_biz_conversation_id')===undefined);
  if(!check())throw BAD;
  out.candidates.push({shop_id:cfg.shopId,buyer_id:buyer,conversation_id:conv,message_id:server});checks.push(check);
 }
 // 2026-12-04 「待回复」列表枚举（无侵入读 store，照着 OneDesk 的全量队列）：
 // conversationMap 只装当前 tab 已加载会话，飞鸽左侧「待回复」筛选下的会话经
 // computed 字段 unClosedConversations / top2WaitingConversations 暴露（MobX6
 // .get()）。这些会话若不在 conversationMap 里，也必须产出候选——否则积压
 // 会话永不进队列（真机铁证：conversationMap size=1、待回复 5 全部漏扫）。
 // 候选走独立 waiting_candidates 通道，不扰动 conversationMap 的分页/coverage。
 if(extended&&(r.unclosed||r.waiting)){
  const waitSeen=new Set();const waitLists=[['waiting',r.waiting],['unclosed',r.unclosed]];
  for(let li=0;li<waitLists.length;li++){
   const list=waitLists[li][1];if(!Array.isArray(list))continue;
   const cap=Math.min(list.length,8);
   for(let wi=0;wi<cap;wi++){
    const model=list[wi];if(!object(model))continue;
    const conv=field(model,'id'),buyer=field(model,'buyerId');
    if(!id(conv)||!id(buyer)||waitSeen.has(conv))continue;
    waitSeen.add(conv);
    if(get(r.conversations,conv)!==undefined)continue; // 已在 conversationMap，主循环已处理
    if(field(model,'closed')===true||field(model,'chattingWithOther')===true)continue;
    const ge=get(r.groups,conv),group=stored(ge);
    if(!group){
     if(historyEnabled&&modelSignal(model)&&ge===undefined){
      history.push({conv,stillMissing:()=>get(r.conversations,conv)===undefined&&
       field(model,'id')===conv&&field(model,'closed')===false&&field(model,'chattingWithOther')===false&&
       modelSignal(model)&&get(r.groups,conv)===ge&&stored(ge)===undefined});
     }
     warn('PENDING_HISTORY_UNVERIFIED');continue;
    }
    const messages=nativeMap(field(group,'map'));
    const last=businessLatest(model,group,conv);
    if(!last){warn('PENDING_LATEST_UNVERIFIED');continue;}
    const anchor=modelSignal(model)?buyerAnchor(last,conv):null;
    const message=anchor||last.model,server=field(message,'serverId'),client=field(message,'id'),
     conversationId=field(message,'conversationId'),content=field(message,'content'),ext=field(message,'ext');
    if(own(ext,'sender_role')==='2')continue;
    if(own(ext,'sender_role')==='4'){systemCard(ext,content);warn('PENDING_SYSTEM_TAIL_UNVERIFIED');continue;}
    if(own(ext,'sender_role')!=='1'){watch(conv,message);warn('PENDING_MESSAGE_ROLE_UNVERIFIED');continue;}
    if(field(message,'type')!==1000){watch(conv,message);warn('PENDING_UNSUPPORTED_TYPE');continue;}
    if(content==='【卡片消息】'&&!cardHasGoodsPayload(ext)){watch(conv,message);warn('PENDING_UNSUPPORTED_TYPE');continue;}
    let reason='';
    if(!id(server)||!id(client))reason='PENDING_MESSAGE_ID_UNVERIFIED';
    else if(conversationId!==conv)reason='PENDING_MESSAGE_SCOPE_UNVERIFIED';
    else if(field(message,'isFakeMessage')!==false)reason='PENDING_MESSAGE_STATE_UNVERIFIED';
    else if(!buyerMatches(message,ext,buyer))reason='PENDING_MESSAGE_SENDER_UNVERIFIED';
    else if(typeof content!=='string'||!content.trim()||content.length>8000)reason='PENDING_MESSAGE_BODY_UNVERIFIED';
    else if(own(ext,'shop_id')!==cfg.shopId)reason='PENDING_MESSAGE_SCOPE_UNVERIFIED';
    if(reason){warn(reason);continue;}
    const security=desc(ext,'security_conversation_id'),biz=desc(ext,'security_biz_conversation_id'),
     securityRaw=rawDesc(ext,'security_conversation_id'),bizRaw=rawDesc(ext,'security_biz_conversation_id');
    if((securityRaw&&(!security||security.value!==conv))||(bizRaw&&(!biz||biz.value!==conv))||
     (!security&&!biz&&conversationId!==conv)){watch(conv,message);warn('PENDING_MESSAGE_SCOPE_UNVERIFIED');continue;}
    // 稳定性核验：computed 列表引用不变 + group/messages 不变 + 消息身份不变。
    // 稳定性核验：group/messages/会话/消息身份不变。computed 列表（unclosed/
    // waiting）是易变数组，不作引用相等校验（有消息到达即重算、引用会变），
    // 只校验该会话仍 open + 尾消息仍为同一买家消息（内容级）。
    const check=()=>{
     return get(r.groups,conv)===ge&&stored(ge)===group&&nativeMap(field(group,'map'))===messages&&
      field(model,'id')===conv&&field(model,'buyerId')===buyer&&field(model,'closed')===false&&
      field(model,'chattingWithOther')===false&&last.stable()&&
      field(message,'serverId')===server&&field(message,'id')===client&&field(message,'conversationId')===conv&&
      field(message,'content')===content&&field(message,'type')===1000&&field(message,'isFakeMessage')===false&&
      field(message,'ext')===ext&&own(ext,'sender_role')==='1'&&own(ext,'shop_id')===cfg.shopId&&
      (security?own(ext,'security_conversation_id')===conv:rawDesc(ext,'security_conversation_id')===undefined)&&
      (biz?own(ext,'security_biz_conversation_id')===conv:rawDesc(ext,'security_biz_conversation_id')===undefined);};
    if(!check())throw BAD;
    out.waiting_candidates.push({shop_id:cfg.shopId,buyer_id:buyer,conversation_id:conv,message_id:server});
    checks.push(check);
   }
  }
 }
 const scannedEnd=start+out.scanned_count;
 if((scannedEnd===count&&!next(iterator).done)||size(r.conversations)!==count||(r.groups?size(r.groups):0)!==nGroups||!same(r,refs())||!initialized(r)||!account()||
  !same(r,refs())||size(r.conversations)!==count||!initialized(r)||!route()||String(performance.timeOrigin)!==cfg.documentEpoch||checks.some(check=>!check()))throw BAD;
 if(history.length&&refs().im===r.im){
  // The host advances the sweep only after a verified final page. Timeouts
  // and reconnects must not skip a conversation in this page's rotation.
  // The running host can read an updated script before its next restart.
  const sweep=cfg.historyOffsetUnit==='sweep'?historyOffset:Math.floor(historyOffset/Math.ceil(count/L.candidates));
  const target=history[sweep%history.length],read=historyReader(r.im);
  if(read&&target.stillMissing())try{
   const result=Reflect.apply(read,r.im,[target.conv]);
   warn('PENDING_HISTORY_REQUESTED');
   try{Promise.prototype.then.call(result,undefined,()=>undefined);}catch(_){}
  }catch(_){}
 }
 out.next_cursor=scannedEnd<count?scannedEnd:0;out.status='READ';return expose();
 }catch(e){out.candidates=[];out.waiting_candidates=[];out.closed_conversations=[];out.next_cursor=0;out.scanned_count=0;out.total_count=0;
 for(const key of Object.keys(out.skipped))out.skipped[key]=0;
 out.status='UNVERIFIED';warn(e===HALT?'PENDING_BUDGET_EXCEEDED':'PENDING_STATE_CHANGED');return expose();}
})
