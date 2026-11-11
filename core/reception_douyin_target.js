/* SDK target observation. No selection, scrolling, input changes or send. */
(function(cfg, mode, readAccount) {
    'use strict';
    const p=cfg.profile,t=p.sdk_target;
    const out={schema_version:1,platform:'douyin',adapter_verified:true,read_only:p.read_only===true,
        identity:{},identity_sources:{},account_identity_verified:false,account_diagnostics:[],account_state:{},
        diagnostics:[],eligibility_diagnostics:[],messages:[],latest_message:null,latest_inbound:null,baseline:{},
        at_latest:false,render_pending:false,composer_empty:false,attachments_present:true,send_enabled:false,replyable:false,
        observation_source:'native_sdk_target',position_proof:{kind:'native_ordered_conversation_tail'}};
    let ops=0; const checks=[],bad=code=>{throw code;};
    const object=o=>o!==null&&(typeof o==='object'||typeof o==='function');
    const own=(o,k)=>{
        if(++ops>100000)bad('SDK_TARGET_READ_LIMIT');
        if(!object(o))return undefined;
        const d=Object.getOwnPropertyDescriptor(o,k);
        if(!d||!Object.hasOwn(d,'value'))return undefined;
        checks.push(()=>{const n=Object.getOwnPropertyDescriptor(o,k);return n&&Object.hasOwn(n,'value')&&n.value===d.value;});
        return d.value;
    };
    const path=(o,keys)=>{for(const k of keys)o=own(o,k);return o;};
    const id=v=>typeof v==='string'&&v.length>0&&v.length<=256&&v===v.trim()&&!/[\x00-\x1f\x7f]/.test(v)&&!/^(0|-1|null|undefined|unknown|none)$/i.test(v);
    const imageURL=value=>{if(typeof value!=='string'||!value.length||value.length>8192||/[\x00-\x20\x7f]/.test(value))return '';
      try{const u=new URL(value);return u.protocol==='https:'&&!u.username&&!u.password&&!u.hash&&(!u.port||u.port==='443')&&
       ['p3-pigeon-sign.ecombdimg.com','p6-pigeon-sign.ecombdimg.com','p9-pigeon-sign.ecombdimg.com'].includes(u.hostname)?value:'';}catch(_){return '';}};
    const map=v=>{try{Map.prototype.has.call(v,null);return v;}catch(_){}
        const m=own(v,'data_');Map.prototype.has.call(m,null);return m;};
    const get=(m,k)=>{const v=Map.prototype.get.call(m,k);checks.push(()=>Map.prototype.get.call(m,k)===v);return v;};
    const admin=o=>{
        if(!object(o))return undefined;
        const keys=Object.getOwnPropertySymbols(o);if(keys.length>8)bad('SDK_TARGET_SCHEMA_CHANGED');
        const s=keys.filter(k=>/mobx/i.test(String(k)));if(s.length!==1)return undefined;
        return own(own(o,s[0]),'values_');
    };
    const stored=e=>path(e,['value_','storedValue']);
    const field=(o,k)=>stored(get(admin(o),k));
    const knownNotice=m=>{
     const text=field(m,'content'),ext=field(m,'ext');
     if(field(m,'type')!==1000)return false;
 const role=own(ext,'sender_role'),kind=own(ext,'type'),conv=field(m,'conversationId');
 // Only observed non-answer templates. A generic robot answer is never skipped.
 const scoped=()=>{const a=own(ext,'security_conversation_id'),b=own(ext,'security_biz_conversation_id');
  return own(ext,'shop_id')===t.shop_id&&(a===conv||b===conv)&&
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
 if(typeof text==='string'&&/^\[[^[\]]{1,14}卡片\]$/.test(text))return true;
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
    const computed=(o,k)=>{const c=get(admin(o),k);
        if(own(c,'dependenciesState_')!==0||own(c,'isComputing_')!==false)bad('SDK_TARGET_MODEL_PENDING');
        return own(c,'value_');};
    const source=fields=>({kind:'window_mobx_mst',global_key:'__monaGlobalStore',
        path:['data','initContextData','Store','instance'],mobx_fields:fields,evidence:p.evidence});
    const route=()=>location.protocol==='https:'&&location.hostname==='im.jinritemai.com'&&
        (!location.port||location.port==='443')&&location.pathname.replace(/\/$/,'')==='/pc_seller_v2/main/workspace';
    try {
        if(mode!=='snapshot'||cfg.platform!=='douyin'||p.send_protocol!=='native_sdk_v1'||!t||
            !['shop_id','operator_id','buyer_id','conversation_id'].every(k=>id(t[k]))||!route())bad('SDK_TARGET_CONFIG_INVALID');
        const epoch=String(performance.timeOrigin),account=readAccount();
        if(epoch!==t.document_epoch||account.account_identity_verified!==true||account.account_diagnostics.length||
            account.identity.shop_id!==t.shop_id||account.identity.operator_id!==t.operator_id)bad('SDK_TARGET_ACCOUNT_CHANGED');
        Object.assign(out,{account_identity_verified:true,account_state:account.account_state,
            identity:{...account.identity},identity_sources:{...account.identity_sources}});
        const ctx=path(window,['__monaGlobalStore','data','initContextData']),root=path(ctx,['Store','instance']);
        const info=field(root,'conversationsInfo');
        if(field(info,'isInitPulling')!==false||field(info,'isPullingConversations')!==false)bad('SDK_TARGET_MODEL_PENDING');
        const conversations=map(field(info,'conversationMap')),groups=map(field(info,'messagesByConversationId'));
        const conversation=stored(get(conversations,t.conversation_id)),group=stored(get(groups,t.conversation_id));
        if(field(conversation,'id')!==t.conversation_id||field(conversation,'buyerId')!==t.buyer_id)bad('SDK_TARGET_ASSOCIATION_CHANGED');
        if(field(conversation,'isPullingHistoryMessage')!==false)bad('SDK_TARGET_MODEL_PENDING');
        const closed=field(conversation,'closed'),other=field(conversation,'chattingWithOther');
        if(typeof closed!=='boolean'||typeof other!=='boolean')bad('SDK_TARGET_STATE_UNVERIFIED');
        const ordered=computed(group,'sortedMessages'),latest=computed(conversation,'lastMessage');
        if(!Array.isArray(ordered)||!ordered.length||ordered.length>1000)bad('SDK_TARGET_MESSAGES_UNAVAILABLE');
        const data=Array.from({length:own(ordered,'length')},(_,i)=>own(ordered,String(i)));
        if(data.at(-1)!==latest){
            let suffix=data.length-1;while(suffix>=0&&knownNotice(data[suffix]))suffix--;
            if(data.slice(suffix+1).filter(m=>m===latest).length!==1)bad('SDK_TARGET_TAIL_CHANGED');
        }
        const messages=map(field(group,'map')),seen=new Set(),notifications=[],notificationChecks=[];
        // Match actual current ObjectNodes. A computed list alone is insufficient.
        const members=new Set();
        const size=Object.getOwnPropertyDescriptor(Map.prototype,'size').get.call(messages);
        if(size>4096)bad('SDK_TARGET_READ_LIMIT');
        for(const [k,e] of Map.prototype.entries.call(messages))members.add(stored(get(messages,k)));
        for(const m of data){
            const server=field(m,'serverId'),conv=field(m,'conversationId'),ext=field(m,'ext'),role=own(ext,'sender_role');
            const sender=field(m,'sender'),text=field(m,'content'),type=field(m,'type');
            if(!members.has(m))bad('SDK_TARGET_MESSAGE_DETACHED');
            if(!id(server)||seen.has(server))bad('SDK_TARGET_MESSAGE_ID_UNVERIFIED');
            if(conv!==t.conversation_id)bad('SDK_TARGET_MESSAGE_CONVERSATION_CHANGED');
            if(field(m,'isFakeMessage')!==false)bad('SDK_TARGET_SYNTHETIC_MESSAGE');
            if(typeof text!=='string'||text.length>20000)bad('SDK_TARGET_MESSAGE_CONTENT_UNVERIFIED');
            // Empty legacy sender is accepted only with the exact official
            // security identity; conflicting populated senders still fail.
            if(role==='1'&&sender!==t.buyer_id&&
                !(sender===''&&own(ext,'security_sender_id')===t.buyer_id))bad('SDK_TARGET_BUYER_CHANGED');
            if(role==='1'||role==='2'){
                for(const key of ['security_conversation_id','security_biz_conversation_id']){
                    const d=object(ext)&&Object.getOwnPropertyDescriptor(ext,key);
                    if(d&&!Object.hasOwn(d,'value'))bad('SDK_TARGET_SCOPE_ACCESSOR_UNVERIFIED');
                }
                const security=own(ext,'security_conversation_id'),biz=own(ext,'security_biz_conversation_id');
                // Native echoes from the logged-in operator omit both security
                // aliases. Require its independent account ID and current model
                // membership instead; present conflicting aliases still fail.
                const localEcho=role==='2'&&sender===t.operator_id&&security===undefined&&biz===undefined;
                if(own(ext,'shop_id')!==t.shop_id||!((security===conv||biz===conv||localEcho)&&
                    (security===undefined||security===conv)&&(biz===undefined||biz===conv)))bad('SDK_TARGET_MESSAGE_SCOPE_CHANGED');
            }
            seen.add(server);
            const notification=knownNotice(m);
            notifications.push(notification);
            if(notification)notificationChecks.push(()=>knownNotice(m));
            // Retain opaque official entries in the baseline/tail. They are
            // neither buyer prompts nor outbound receipts nor AI history.
            const conversational=role==='1'||role==='2';
            const image=role==='1'&&type===1000&&text==='[图片]'?imageURL(own(ext,'imageUrl')):'';
            const kind=image?'image':conversational&&type===1000&&text.trim()&&text.trim()!=='【卡片消息】'&&!/^\[(图片|视频|语音|商品|订单|文件)\]$/.test(text.trim())?'text':'unverified';
            out.messages.push({message_id:server,id_kind:'platform',conversation_id:conv,text:conversational?text:'',kind,
                direction:role==='1'?'inbound':role==='2'?'outbound':'system',...(image?{image_url:image}:{})});
        }
        out.identity.customer_id=t.buyer_id;out.identity.conversation_id=t.conversation_id;
        out.identity_sources.customer_id=source(['conversationsInfo','conversationMap','buyerId']);
        out.identity_sources.conversation_id=source(['conversationsInfo','conversationMap','id']);
        const allIds=out.messages.map(m=>m.message_id),ignored=[];
        // Only independently observed notification templates can trail the
        // exchange. Other role-4 content (including robot replies) still blocks.
        while(notifications.at(-1)===true){
            ignored.unshift(out.messages.pop().message_id);notifications.pop();
        }
        if(!out.messages.length)bad('SDK_TARGET_NO_BUSINESS_MESSAGE');
        out.latest_message=out.messages.at(-1);out.latest_inbound=[...out.messages].reverse().find(m=>m.direction==='inbound')||null;
        // Do not disturb a human editor, even when it belongs to another customer.
        const editors=[...document.querySelectorAll('#im-input-box textarea, #im-input-box [contenteditable="true"]')];
        out.composer_empty=editors.every(e=>!String(e.value??e.textContent??'').trim());
        out.attachments_present=[...document.querySelectorAll('#im-input-box input[type="file"]')].some(e=>e.files&&e.files.length>0)||
            document.querySelectorAll('#im-input-box img,#im-input-box video,#im-input-box audio,#im-input-box canvas').length>0;
        const sdk=own(ctx,'im');let proto=sdk,send,check;
        for(let depth=0;object(proto)&&depth<5;depth++,proto=Object.getPrototypeOf(proto)){
            if(!send)send=own(proto,'sendText');if(!check)check=own(proto,'checkCanSendMessage');
        }
        out.send_enabled=typeof send==='function'&&typeof check==='function'&&!closed&&!other;
        out.at_latest=true; // Native ordered tail, not a claim about viewport geometry.
        const ids=out.messages.map(m=>m.message_id),inbound=out.latest_inbound||{};
        out.baseline={document_epoch:epoch,message_ids:ids,model_message_ids:allIds,model_count:allIds.length,
            tail_server_id:allIds.at(-1),business_tail_server_id:ids.at(-1),ignored_notification_tail_ids:ignored,
            latest_message_id:ids.at(-1),latest_inbound_id:inbound.message_id||'',
            latest_inbound_text:inbound.text||'',latest_inbound_kind:inbound.kind||'',
            ...(inbound.kind==='image'?{latest_inbound_image_url:inbound.image_url}:{})};
        if(closed||other)out.eligibility_diagnostics.push('SDK_TARGET_NOT_ASSIGNED');
        if(!out.composer_empty||out.attachments_present)out.eligibility_diagnostics.push('MANUAL_INPUT_PRESENT');
        if(out.latest_message.direction==='inbound'&&!['text','image'].includes(out.latest_message.kind))out.eligibility_diagnostics.push('SDK_TARGET_MEDIA_REQUIRES_RECOGNITION');
        if(out.latest_message.direction==='system')out.eligibility_diagnostics.push('SDK_TARGET_SYSTEM_TAIL');
        const again=readAccount();
        if(!route()||String(performance.timeOrigin)!==epoch||again.account_identity_verified!==true||
            again.identity.shop_id!==t.shop_id||again.identity.operator_id!==t.operator_id||notificationChecks.some(c=>!c())||checks.some(c=>!c())||
            Object.getOwnPropertyDescriptor(Map.prototype,'size').get.call(messages)!==size)bad('SDK_TARGET_CHANGED_DURING_READ');
        out.replyable=out.send_enabled&&out.composer_empty&&!out.attachments_present&&
            out.latest_message===out.latest_inbound&&['text','image'].includes(out.latest_message.kind);
        return out;
    } catch(e) {
        out.diagnostics.push(typeof e==='string'?e:'SDK_TARGET_SCHEMA_CHANGED');
        out.at_latest=false;out.replyable=false;out.render_pending=true;return out;
    }
})
