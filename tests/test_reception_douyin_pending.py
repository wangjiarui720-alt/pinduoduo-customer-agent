"""Official pending candidate reads never execute getters or application actions."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

SOURCE = (Path(__file__).resolve().parents[1] / "core/reception_douyin_pending.js").read_text("utf-8")
HARNESS = r"""
const input=JSON.parse(require('fs').readFileSync(0,'utf8'));let getters=0,actions=0,accountCalls=0;
const values=new WeakMap(),symbol=Symbol('mobx administration');
// 2026-11-20 飞鸽页面升级 MobX 6 后，ObservableObject 字段是直接属性 getter
// （无副作用），target/reader 的合法读取路径就是属性访问；MobX5 时代的
// "forbidden getter" 防副作用守卫随之退役——模型字段改为从 entries 取值的
// 普通 getter（symbol/values_ admin 链保留，供仍走 MobX5 形状的 reader 使用）。
// 显式 accessor 场景（computedAccessor/secureSenderAccessor/bizAccessor/
// freightHeaderAccessor）保留 throw 验证「不可信值必须拒绝」，不再计数。
function model(fields){const out={},entries=new Map();for(const [k,v] of Object.entries(fields)){
 entries.set(k,{value_:{storedValue:v}});Object.defineProperty(out,k,{get(){const e=entries.get(k);return e?e.value_.storedValue:undefined;}});}
 Object.defineProperty(out,symbol,{value:{values_:entries}});values.set(out,entries);return out;}
const store=(m,k,v)=>values.get(m).set(k,{value_:{storedValue:v}}),wrap=m=>({value_:{storedValue:m}});
const message=model({id:'client-one',serverId:'message-one',conversationId:'conv-one',sender:'buyer-one',
 content:'PRIVATE_TEXT',type:1000,isFakeMessage:false,ext:{sender_role:'1',shop_id:'shop-one',
 security_conversation_id:'conv-one',security_biz_conversation_id:'conv-one'}});
const messages=new Map([['cache-key',wrap(message)]]),group=model({map:messages});
const conversation=model({id:'conv-one',buyerId:'buyer-one',closed:false,chattingWithOther:false,isPullingHistoryMessage:false});
const computed={value_:message,dependenciesState_:0,isComputing_:false};values.get(conversation).set('lastMessage',computed);
const conversations=new Map([['conv-one',wrap(conversation)]]),groups=new Map([['conv-one',wrap(group)]]);
const info=model({conversationMap:conversations,messagesByConversationId:groups,isInitPulling:false,isPullingConversations:false});
const root=model({conversationsInfo:info});
global.window={__monaGlobalStore:{data:{initContextData:{Store:{instance:root}}}}};
global.location={protocol:'https:',hostname:'im.jinritemai.com',port:'',pathname:'/pc_seller_v2/main/workspace'};
global.performance={timeOrigin:1000};global.document={querySelectorAll(){actions++;throw Error('no DOM');}};
const mode=input.mode;
if(input.count===0){conversations.clear();groups.clear();}
for(let i=1;i<(input.count||1);i++){
 const conv='conv-'+i,buyer='buyer-'+i,msg=model({id:'client-'+i,serverId:'message-'+i,conversationId:conv,sender:buyer,
 content:'SYNTHETIC',type:1000,isFakeMessage:false,ext:{sender_role:'1',shop_id:'shop-one',security_conversation_id:conv,security_biz_conversation_id:conv}}),
 c=model({id:conv,buyerId:buyer,closed:false,chattingWithOther:false,isPullingHistoryMessage:false});
 values.get(c).set('lastMessage',{value_:msg,dependenciesState_:0,isComputing_:false});
 conversations.set(conv,wrap(c));groups.set(conv,wrap(model({map:new Map([['cache-'+i,wrap(msg)]])})));}
if(input.blocked){let i=0;for(const entry of conversations.values()){
 const c=entry.value_.storedValue;if(i++<input.blocked)store(c,'closed',true);}}
if(mode==='dirty')computed.dependenciesState_=1;
if(mode==='computing')computed.isComputing_=true;
if(mode==='computedAccessor')Object.defineProperty(computed,'value_',{get(){throw Error('forbidden');}});
if(mode==='buyer')store(message,'sender','other-buyer');
if(mode.startsWith('secureSender')){
 store(message,'sender',mode==='secureSenderConflict'?'different-buyer':'');
 if(mode==='secureSenderNull')store(message,'sender',null);
 if(mode==='secureSenderUndefined')store(message,'sender',undefined);
 const ext=values.get(message).get('ext').value_.storedValue;
 if(mode==='secureSenderAccessor')Object.defineProperty(ext,'security_sender_id',{get(){throw Error('forbidden');}});
 else if(mode!=='secureSenderMissing')ext.security_sender_id=mode==='secureSenderWrong'?'other-buyer':'buyer-one';
}
if(mode.startsWith('senderReview')){
 store(message,'sender',mode==='senderReviewConflict'?'other-buyer':'');
 const ext=values.get(message).get('ext').value_.storedValue;
 ext.type='text';
 delete ext.security_conversation_id;
 if(mode!=='senderReviewNoSignal')store(conversation,'unreadCount',1);
 if(mode==='senderReviewWrongScope')ext.security_biz_conversation_id='other-conversation';
 if(mode==='senderReviewWrongShop')ext.shop_id='other-shop';
 if(mode==='senderReviewSystem')ext.im_sender_role='4';
 if(mode==='senderReviewSecure')ext.security_sender_id='buyer-one';
}
if(mode==='outbound'){
 // 客服发出的消息（2026-11-14 human_replies 采集后合法记录客服文本）：
 // 不能复用买家哨兵文本 PRIVATE_TEXT——换专属客服文本，保留"不当候选"
 // 断言语义。
 const outbound=model({id:'outbound-client',serverId:'outbound-server-1',conversationId:'conv-one',sender:'operator',
  content:'客服已回复，此文本供 human_replies 断言',type:1000,isFakeMessage:false,ext:{sender_role:'2',shop_id:'shop-one',security_conversation_id:'conv-one',security_biz_conversation_id:'conv-one'}});
 messages.set('outbound',wrap(outbound));computed.value_=outbound;
 values.get(group).set('sortedMessages',{value_:[outbound],dependenciesState_:0,isComputing_:false});
}
if(mode==='closed')store(conversation,'closed',true);
if(mode==='otherAgent')store(conversation,'chattingWithOther',true);
if(mode==='pulling')store(info,'isPullingConversations',true);
if(mode.startsWith('unhydratedGroups')){
 store(info,'messagesByConversationId',mode==='unhydratedGroupsInvalid'?[]:undefined);
 if(mode==='unhydratedGroupsLoading')store(info,'isInitPulling',true);
}
const pulls=[];let finishPull;
if(mode.startsWith('lazyHistory')){
 const ctx=window.__monaGlobalStore.data.initContextData;
 for(const [key,entry] of conversations){
  store(entry.value_.storedValue,'unreadCount',mode==='lazyHistoryNoSignal'?0:1);
  if(mode==='lazyHistoryEmpty')messages.clear();
  else if(mode!=='lazyHistoryAlreadyLoaded')groups.delete(key);
 }
 class NativeIM{
  pullMessagesByConversationId(id){
   if(this!==ctx.im||!conversations.has(id))throw Error('unbound history request');
   pulls.push(id);
   const c=conversations.get(id).value_.storedValue;
   store(c,'isPullingHistoryMessage',true);
   finishPull=()=>{
    messages.set('cache-key',wrap(message));groups.set(id,wrap(group));store(c,'isPullingHistoryMessage',false);
   };
   return Promise.resolve();
  }
 }
 ctx.im=new NativeIM();
 if(mode==='lazyHistoryAccessor')Object.defineProperty(ctx.im,'pullMessagesByConversationId',{
  get(){getters++;throw Error('unexpected application getter');}
 });
 if(mode==='lazyHistoryClosed')store(conversation,'closed',true);
 if(mode==='lazyHistoryWrongBuyer')store(conversation,'buyerId','');
 if(mode==='lazyHistoryPulling')store(conversation,'isPullingHistoryMessage',true);
}
if(mode==='fake')store(message,'isFakeMessage',true);
if(mode==='media')store(message,'type',2000);
if(mode==='missingServer')store(message,'serverId','');
if(mode==='emptyBody')store(message,'content',' ');
if(mode==='unknownRole')values.get(message).get('ext').value_.storedValue.sender_role='9';
if(mode==='wrongShop')store(message,'ext',{sender_role:'1',shop_id:'other-shop',security_conversation_id:'conv-one',security_biz_conversation_id:'conv-one'});
if(mode==='missingBiz')delete values.get(message).get('ext').value_.storedValue.security_biz_conversation_id;
if(mode==='missingSecurity')delete values.get(message).get('ext').value_.storedValue.security_conversation_id;
if(mode==='bothMissing'){delete values.get(message).get('ext').value_.storedValue.security_conversation_id;delete values.get(message).get('ext').value_.storedValue.security_biz_conversation_id;}
if(mode==='bizAccessor')Object.defineProperty(values.get(message).get('ext').value_.storedValue,'security_biz_conversation_id',{get(){throw Error('forbidden');}});
if(mode==='duplicateServer')messages.set('duplicate',wrap(model({id:'other-client',serverId:'message-one',conversationId:'conv-one'})));
if(mode==='duplicateClient')messages.set('duplicate',wrap(model({id:'client-one',serverId:'message-two',conversationId:'conv-one'})));
if(mode==='largeHistory')for(let i=0;i<4096;i++)messages.set('old-'+i,wrap(model({id:'old-client-'+i,serverId:'old-server-'+i,conversationId:'conv-one'})));
if(mode==='denseHistoryPage')for(const [conv,entry] of groups){
 const history=values.get(entry.value_.storedValue).get('map').value_.storedValue;
 for(let i=0;i<3999;i++)history.set('older-'+i,wrap(model({
  id:'older-client-'+i,serverId:'older-server-'+i,conversationId:conv})));
}
if(['noticeTail','robotTail','dirtyNoticeTail','timeoutNotice','timeoutWithSystemCard','nearTimeoutNotice'].includes(mode)){
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:mode==='robotTail'?'机器人回复':mode==='nearTimeoutNotice'?'当前会话已长时间未回复，机器人已代答':
   mode.startsWith('timeout')?'当前会话已长时间未回复，若后续仍未回复，平台可能主动介入处理。':'[用户正在浏览订单卡片]',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 messages.set('notice',wrap(notice));computed.value_=notice;
 const rows=[message];
 if(mode==='timeoutWithSystemCard'){const card=model({id:'card-client',serverId:'card-server',conversationId:'conv-one',sender:'platform',
  content:'【卡片消息】',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});messages.set('card',wrap(card));rows.push(card);}
 rows.push(notice);
 values.get(group).set('sortedMessages',{value_:rows,dependenciesState_:mode==='dirtyNoticeTail'?1:0,isComputing_:false});
}
let freightExt=null;
if(mode==='wideCardTail'){
 // 2026-11-11 实测（KAYGUM）：平台同款卡出现全角括号变体【邀请下单卡片】，
 // 半角白名单曾把会话封在尾部。
 const card=model({id:'card-client',serverId:'card-server',conversationId:'conv-one',sender:'platform',
  content:'【邀请下单卡片】',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 messages.set('card',wrap(card));computed.value_=card;
 values.get(group).set('sortedMessages',{value_:[message,card],dependenciesState_:0,isComputing_:false});
}
if(mode==='afterSalesAssistantTail'){
 // 2026-11-13 实测：售后小助手自动同意申请（role-4 平台文本卡，不匹配
 // 白名单）也计入飞鸽回复率考核，有买家锚点时必须产出收尾候选。
 const card=model({id:'card-client',serverId:'card-server',conversationId:'conv-one',sender:'platform',
  content:'售后小助手自动同意申请',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 messages.set('card',wrap(card));computed.value_=card;
 values.get(group).set('sortedMessages',{value_:[message,card],dependenciesState_:0,isComputing_:false});
}
if(mode==='unknownCardTail'||mode==='unknownTextTail'){
 const card=model({id:'card-client',serverId:'card-server',conversationId:'conv-one',sender:'platform',
  content:mode==='unknownCardTail'?'【卡片消息】':'消费者刚刚查看了商品69312675350576460936',type:1000,isFakeMessage:false,
  ext:mode==='unknownCardTail'?{sender_role:'4',type:'template_card',card_header:JSON.stringify({cardSourceScene:'product_browse_other',templateType:'pigeon_browse_card'})}:{sender_role:'4'}});
 messages.set('card',wrap(card));computed.value_=card;
 values.get(group).set('sortedMessages',{value_:[message,card],dependenciesState_:0,isComputing_:false});
}
if(mode==='productBrowseTail'||mode==='productBrowseOnly'||mode==='productBrowseTextTail'||mode==='afterSalesAutoAgreeTail'){
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:mode==='productBrowseTextTail'?'用户正在查看商品69312675350576460936':(mode==='afterSalesAutoAgreeTail'?'因买家已有效举证商品存在品质问题，系统自动同意买家退款申请':'消费者正在查看了商品69312675350576460936'),type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 messages.set('notice',wrap(notice));computed.value_=notice;
 const rows=mode==='productBrowseOnly'?[notice]:[message,notice];
 values.get(group).set('sortedMessages',{value_:rows,dependenciesState_:0,isComputing_:false});
}
if(mode==='refundResultTail'||mode==='assistWarningCardTail'){
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:mode==='refundResultTail'?'同意退款，退款成功':'【卡片消息】',type:1000,isFakeMessage:false,
  ext:mode==='refundResultTail'?{sender_role:'4'}:{sender_role:'4',type:'template_card',im_sender_role:'4',
   systemHint:'1',houston_unread_type:'0',card_header:JSON.stringify({cardSourceScene:'assist_solution_warning_tip',templateType:'pigeon_system_card'})}});
 messages.set('notice',wrap(notice));computed.value_=notice;
 values.get(group).set('sortedMessages',{value_:[message,notice],dependenciesState_:0,isComputing_:false});
}
if(mode==='staleAnchorTail'){
 // 预览指向较早的通知，尾部还有后到的买家消息：锚点失配不得否决。
 const noticeA=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:'[用户正在浏览订单卡片]',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 const newer=model({id:'buyer-client-2',serverId:'message-two',conversationId:'conv-one',sender:'buyer-one',
  content:'还在吗',type:1000,isFakeMessage:false,ext:{sender_role:'1',shop_id:'shop-one',
  security_conversation_id:'conv-one',security_biz_conversation_id:'conv-one'}});
 messages.set('notice',wrap(noticeA));computed.value_=noticeA;
 messages.set('cache-newer',wrap(newer));
 values.get(group).set('sortedMessages',{value_:[message,noticeA,newer],dependenciesState_:0,isComputing_:false});
}
if(mode==='rehydratedAnchorTail'){
 // 2026-11-11 实测（'anchor' 卡死 5 小时）：页面重水合后同一消息在
 // 数组里是另一实例，对象身份比较永远失败。须按 会话ID+服务端ID 匹配。
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:'[用户正在浏览订单卡片]',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 const twin=model({id:'notice-client-2',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:'[用户正在浏览订单卡片]',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 messages.set('notice',wrap(notice));computed.value_=notice;
 values.get(group).set('sortedMessages',{value_:[message,twin],dependenciesState_:0,isComputing_:false});
}
if(mode==='duplicateNoticeTail'){
 // 2026-11-11 实测：平台可能把同一张通知模型插入两次，恰好一次的校验
 // 曾让整条会话永远 latest_unverified（永不成为候选）。
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:'[用户正在浏览订单卡片]',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 messages.set('notice',wrap(notice));computed.value_=notice;
 values.get(group).set('sortedMessages',{value_:[message,notice,notice],dependenciesState_:0,isComputing_:false});
}
if(mode==='noRoleTextTail'){
 // 平台文本可能完全缺 sender_role（如“服务态度预警”）：买家恒为 role-1、
 // 客服恒为 role-2，缺角色即平台文本，内容头允许进巡查行。
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:'本会话涉及服务态度问题，请及时回复以避免进一步升级',type:1000,isFakeMessage:false,ext:{}});
 messages.set('notice',wrap(notice));computed.value_=notice;
 values.get(group).set('sortedMessages',{value_:[message,notice],dependenciesState_:0,isComputing_:false});
}
if(mode==='warningRole3Tail'){
 // 2026-11-14 实测：role-3 平台服务态度预警卡（type=1005）封尾盖住买家
 // 消息——此前永不成为候选而积压（81 分钟/1 小时未回）。与 role-4 同
 // 构：有买家锚点时输出收尾候选。
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:'您与买家的服务存在态度风险，请及时处理',type:1005,isFakeMessage:false,ext:{sender_role:'3'}});
 messages.set('notice',wrap(notice));computed.value_=notice;
 values.get(group).set('sortedMessages',{value_:[message,notice],dependenciesState_:0,isComputing_:false});
}
if(mode==='walkHoleTail'){
 // 2026-11-14 实测：MobX 快照 data 偶发空洞（'walk' 曾把会话永久排除
 // 在候选之外）。向上回退必须找到买家消息而不是放弃整条会话。
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:'[用户正在浏览订单卡片]',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 messages.set('notice',wrap(notice));computed.value_=notice;
 values.get(group).set('sortedMessages',{value_:[message,'corrupted-hole'],dependenciesState_:0,isComputing_:false});
}
if(mode==='humanReplyTail'){
 // 2026-11-14 人工回复采集：人工客服（role-2）尾消息输出 serverId+文本，
 // Python 侧凭 AI 发送占位判别人工/AI 后入库学习闭环。
 const human=model({id:'human-client',serverId:'human-server-1',conversationId:'conv-one',sender:'operator',
  content:'人工已为您处理售后问题',type:1000,isFakeMessage:false,ext:{sender_role:'2'}});
 messages.set('human',wrap(human));computed.value_=human;
 values.get(group).set('sortedMessages',{value_:[message,human],dependenciesState_:0,isComputing_:false});
}
if(['signalWelcomeTail','signalNoticeTail','signalClosed','signalNoBuyer'].includes(mode)){
 // 2026-11-26 会话级信号授权（用户权威标准）：未读红点/回复倒计时过期
 // 是平台完成标准。signalClosed 同时 closed=true（平台禁止发送）。
 store(conversation,'unreadCount',1);
 if(mode==='signalNoticeTail')store(conversation,'countdownTime',1);
 if(mode==='signalClosed')store(conversation,'closed',true);
}
if(mode==='signalWelcomeTail'){
 // 欢迎语/机器人代答尾（role-2，商家配置自动回复）+ 未读信号。
 const welcome=model({id:'w-client',serverId:'w-server',conversationId:'conv-one',sender:'agent',
  content:'Hi，欢迎光临本店，请问有什么可以帮助您?',type:1000,isFakeMessage:false,ext:{sender_role:'2'}});
 messages.set('welcome',wrap(welcome));computed.value_=welcome;
 values.get(group).set('sortedMessages',{value_:[message,welcome],dependenciesState_:0,isComputing_:false});
}
if(mode==='signalNoticeTail'){
 // 平台服务态度预警卡尾（role-4 白名单文案）+ 倒计时已过期。
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:'当前会话已长时间未回复，若后续仍未回复，平台可能主动介入处理。',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 messages.set('notice',wrap(notice));computed.value_=notice;
 values.get(group).set('sortedMessages',{value_:[message,notice],dependenciesState_:0,isComputing_:false});
}
if(mode==='signalNoBuyer'){
 // 信号成立但纯通知会话（无任何买家消息）：锚点升级无落点，维持跳过。
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:'[用户正在浏览订单卡片]',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 messages.set('notice',wrap(notice));computed.value_=notice;
 values.get(group).set('sortedMessages',{value_:[notice],dependenciesState_:0,isComputing_:false});
}
if(mode.startsWith('freight')){
 const header={cardSourceScene:'privilege_card_freight_guarantee_new',templateType:'pigeon_guarantee_card',cardEntityType:'plan_button_dynamic'};
 if(mode==='freightWrongScene')header.cardSourceScene='other';
 if(mode==='freightWrongTemplate')header.templateType='other';
 if(mode==='freightWrongEntity')header.cardEntityType='other';
 freightExt={sender_role:'4',type:'template_card',im_sender_role:'4',systemHint:'1',houston_unread_type:'0',card_header:JSON.stringify(header)};
 if(mode==='freightWrongExtType')freightExt.type='other';
 if(mode==='freightWrongImRole')freightExt.im_sender_role='1';
 if(mode==='freightWrongSystemHint')freightExt.systemHint='0';
 if(mode==='freightWrongUnread')freightExt.houston_unread_type='1';
 if(mode==='freightOversized')freightExt.card_header=' '.repeat(4097);
 if(mode==='freightInvalidJson')freightExt.card_header='{';
 if(mode==='freightHeaderObject')freightExt.card_header=header;
 if(mode==='freightHeaderAccessor')Object.defineProperty(freightExt,'card_header',{get(){throw Error('forbidden');}});
 // 2026-11-20 起生产 reader 对 im_sender_role==='4' 的卡做系统卡纠正
// （L138），伪造形态若保留 im_sender_role='4' 会被误当平台卡放行 card_reply
// ——伪造场景必须剥离系统标记，保持纯买家 role-1 卡（direction=inbound）。
if(mode==='freightRole1')Object.assign(freightExt,{sender_role:'1',shop_id:'shop-one',security_conversation_id:'conv-one',security_biz_conversation_id:'conv-one'}),delete freightExt.im_sender_role;
 const card=model({id:'card-client',serverId:'card-server',conversationId:'conv-one',sender:mode==='freightRole1'?'buyer-one':'platform',
  content:'【卡片消息】',type:1000,isFakeMessage:false,ext:freightExt});
 messages.set('card',wrap(card));const rows=[message,card];
 if(mode==='freightWithTimeout'){const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
  content:'当前会话已长时间未回复，若后续仍未回复，平台可能主动介入处理。',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
  messages.set('notice',wrap(notice));rows.push(notice);}
 computed.value_=rows.at(-1);values.get(group).set('sortedMessages',{value_:rows,dependenciesState_:0,isComputing_:false});
}
if(mode==='waiting'){
 // 2026-12-04 待回复列表外的会话（照着 OneDesk 全量队列）：unClosedConversations
 // 是 computed（.get()），返回一个不在 conversationMap 里的开放会话；其消息组
 // 已在 messagesByConversationId。扫描器必须经 waiting_candidates 通道产出候选。
 const wConv=model({id:'conv-wait',buyerId:'buyer-wait',closed:false,chattingWithOther:false,isPullingHistoryMessage:false});
 const wMsg=model({id:'client-wait',serverId:'message-wait',conversationId:'conv-wait',sender:'buyer-wait',
  content:'WAITING_TEXT',type:1000,isFakeMessage:false,ext:{sender_role:'1',shop_id:'shop-one',security_conversation_id:'conv-wait',security_biz_conversation_id:'conv-wait'}});
 values.get(wConv).set('lastMessage',{value_:wMsg,dependenciesState_:0,isComputing_:false});
 groups.set('conv-wait',wrap(model({map:new Map([['cache-wait',wrap(wMsg)]])})));
 const wList=[wConv];values.get(info).set('unClosedConversations',{get:()=>wList});
}
if(mode==='waitingClosed'){
 // 同上，但待回复列表外的会话已关闭（平台禁止发送）→ 不得产出候选。
 const wConv=model({id:'conv-wait',buyerId:'buyer-wait',closed:true,chattingWithOther:false,isPullingHistoryMessage:false});
 const wMsg=model({id:'client-wait',serverId:'message-wait',conversationId:'conv-wait',sender:'buyer-wait',
  content:'WAITING_TEXT',type:1000,isFakeMessage:false,ext:{sender_role:'1',shop_id:'shop-one',security_conversation_id:'conv-wait',security_biz_conversation_id:'conv-wait'}});
 values.get(wConv).set('lastMessage',{value_:wMsg,dependenciesState_:0,isComputing_:false});
 groups.set('conv-wait',wrap(model({map:new Map([['cache-wait',wrap(wMsg)]])})));
 const wList=[wConv];values.get(info).set('unClosedConversations',{get:()=>wList});
}
const account=()=>{accountCalls++;if(mode==='rootChange'&&accountCalls===2)window.__monaGlobalStore.data.initContextData.Store.instance=model({conversationsInfo:info});
 if(mode==='lazyHistoryChangedOwner'&&accountCalls===2)window.__monaGlobalStore.data.initContextData.im={};
 if(mode==='bodyChange'&&accountCalls===2)store(message,'content','CHANGED_PRIVATE_TEXT');
 if(mode==='freightMutatedHeader'&&accountCalls===2)freightExt.card_header=JSON.stringify({cardSourceScene:'other',templateType:'pigeon_guarantee_card',cardEntityType:'plan_button_dynamic'});
 return {schema_version:1,platform:'douyin',account_identity_verified:mode!=='account',account_diagnostics:[],identity:{shop_id:'shop-one',operator_id:'operator-one'}};};
const run=eval(input.source),cfg={shopId:'shop-one',operatorId:'operator-one',documentEpoch:'1000',
 cursor:input.cursor??0,historyOffset:input.historyOffset,historyOffsetUnit:input.historyOffsetUnit};
if(input.extended!==false)cfg.diagnosticsVersion=1;
if(input.observeClosed===true)cfg.observeClosed=true;
if(input.messageEvidenceDetails===true)cfg.messageEvidenceDetails=true;
const result=run(cfg,account);
let followup=null;
if(input.followup&&finishPull){finishPull();followup=run(cfg,account);}
process.stdout.write(JSON.stringify({result,getters,actions,accountCalls,pulls,followup}));
"""


@unittest.skipUnless(shutil.which("node"), "Node required")
class PendingReaderTests(unittest.TestCase):
    def read(self, mode="valid", source=SOURCE, *, count=None, cursor=0, blocked=0, extended=True,
             expected_pulls=(), history_offset=0, legacy_offset=False, followup=False, observe_closed=True,
             message_evidence_details=False):
        fixture = {"source": source, "mode": mode, "count": count, "cursor": cursor, "blocked": blocked,
                   "extended": extended, "followup": followup, "observeClosed": observe_closed,
                   "messageEvidenceDetails": message_evidence_details}
        if history_offset is not None:
            fixture["historyOffset"] = history_offset
            if not legacy_offset:
                fixture["historyOffsetUnit"] = "sweep"
        p = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps(fixture), capture_output=True,
            text=True, encoding="utf-8", timeout=15, check=True)
        raw = json.loads(p.stdout)
        self.assertEqual((raw["getters"], raw["actions"]), (0, 0))
        self.assertEqual(raw["pulls"], list(expected_pulls))
        self.assertNotIn("PRIVATE_TEXT", p.stdout)
        self.assertFalse(raw["result"]["can_send"])
        return (raw["result"], raw["followup"]) if followup else raw["result"]

    def test_pending_signal_loads_missing_history_before_submitting_a_candidate(self):
        for mode in ("lazyHistory", "lazyHistoryEmpty"):
            with self.subTest(mode=mode):
                initial, loaded = self.read(mode, expected_pulls=("conv-one",), followup=True)
                self.assertEqual(initial["status"], "READ")
                self.assertEqual(initial["candidates"], [])
                self.assertIn("PENDING_HISTORY_REQUESTED", initial["diagnostics"])
                self.assertEqual([row["message_id"] for row in loaded["candidates"]], ["message-one"])

    def test_waiting_list_conversation_outside_conversation_map_emits_candidate(self):
        raw = self.read("waiting")
        self.assertEqual(raw["waiting_candidates"],
                         [{"shop_id": "shop-one", "buyer_id": "buyer-wait",
                           "conversation_id": "conv-wait", "message_id": "message-wait"}])

    def test_waiting_list_closed_conversation_is_skipped(self):
        raw = self.read("waitingClosed")
        self.assertEqual(raw["waiting_candidates"], [])

    def test_message_verification_reports_only_constant_codes_to_the_new_reader(self):
        for mode, reason in (
            ("missingServer", "ID"), ("wrongShop", "SCOPE"), ("bizAccessor", "SCOPE"),
            ("fake", "STATE"), ("buyer", "SENDER"), ("emptyBody", "BODY"),
            ("unknownRole", "ROLE"),
        ):
            with self.subTest(mode=mode):
                raw = self.read(mode, message_evidence_details=True)
                self.assertEqual(raw["candidates"], [])
                self.assertEqual(raw["skipped"]["message_unverified"], 1)
                self.assertEqual(raw["diagnostics"],
                                 ["PENDING_MESSAGE_UNVERIFIED", f"PENDING_MESSAGE_{reason}_UNVERIFIED"])
                old = self.read(mode)
                self.assertEqual(old["diagnostics"], ["PENDING_MESSAGE_UNVERIFIED"])

    def test_history_pull_requires_authoritative_signal_and_current_native_owner(self):
        for mode in ("lazyHistoryNoSignal", "lazyHistoryAccessor", "lazyHistoryClosed",
                     "lazyHistoryWrongBuyer", "lazyHistoryPulling", "lazyHistoryChangedOwner"):
            with self.subTest(mode=mode):
                raw = self.read(mode)
                self.assertEqual(raw["candidates"], [])
                self.assertNotIn("PENDING_HISTORY_REQUESTED", raw["diagnostics"])
        self.assertEqual(self.read("lazyHistoryPulling")["diagnostics"], ["PENDING_HISTORY_LOADING"])
        self.assertEqual(len(self.read("lazyHistoryAlreadyLoaded")["candidates"]), 1)
        self.assertEqual(self.read("lazyHistory", extended=False)["candidates"], [])
        old = self.read("lazyHistoryPulling", history_offset=None)
        self.assertEqual(old["diagnostics"], ["PENDING_CONVERSATION_UNVERIFIED"])
        self.assertEqual(self.read("lazyHistory", history_offset=None)["candidates"], [])

    def test_history_pull_is_bounded_per_store_batch(self):
        raw = self.read("lazyHistory", count=6, expected_pulls=("conv-one",))
        self.assertEqual(raw["scanned_count"], 6)
        self.assertEqual(raw["candidates"], [])
        self.read("lazyHistory", count=6, history_offset=5, expected_pulls=("conv-5",))
        self.read("lazyHistory", count=64, cursor=32, history_offset=0, expected_pulls=("conv-32",))
        self.read("lazyHistory", count=64, cursor=32, history_offset=1, expected_pulls=("conv-33",))
        self.read("lazyHistory", count=64, cursor=32, history_offset=3, legacy_offset=True,
                  expected_pulls=("conv-33",))

    def test_clean_native_latest_is_only_a_candidate_reference(self):
        raw = self.read()
        self.assertEqual(raw["status"], "READ")
        self.assertEqual(raw["candidates"], [{"shop_id": "shop-one", "buyer_id": "buyer-one",
            "conversation_id": "conv-one", "message_id": "message-one"}])
        self.assertNotIn("content", raw["candidates"][0])

    def test_known_notification_tail_preserves_pending_buyer_but_robot_or_dirty_view_blocks(self):
        self.assertEqual(self.read('noticeTail')['candidates'][0]['message_id'], 'message-one')
        for mode in ('robotTail', 'dirtyNoticeTail'):
            self.assertEqual(self.read(mode)['candidates'], [])

    def test_session_signal_upgrades_platform_tails_to_buyer_reply(self):
        """2026-11-26 会话级信号授权（用户权威标准：平台提示=完成标准）：
        未读红点/回复倒计时过期出现且会话开放时，欢迎语尾（role-2 商家自动
        回复）与平台预警卡尾（role-4）不再只是收尾候选或跳过——候选锚点
        升级为最后一条买家消息，交聚焦读取器理解全部上下文并回复。会话已
        关闭（closed=true，平台禁止发送）不授权；无买家锚点的纯通知会话
        维持跳过（收尾候选/巡查路径不变）。"""
        raw = self.read('signalWelcomeTail')
        self.assertEqual(raw['candidates'][0]['message_id'], 'message-one')
        self.assertEqual(raw['agent_tails'], [])
        raw = self.read('signalNoticeTail')
        self.assertEqual(raw['candidates'][0]['message_id'], 'message-one')
        self.assertEqual(raw['card_replies'], [])
        self.assertEqual(self.read('signalClosed')['candidates'], [])
        self.assertEqual(self.read('signalNoBuyer')['candidates'], [])

    def test_session_signal_absent_keeps_legacy_tail_verdicts(self):
        """无会话级信号（未读=0、无倒计时）时，欢迎语尾/预警卡尾维持原
        判定（agent_tails/card_replies 收尾候选），不得凭空升级为回复候选。"""
        raw = self.read('robotTail')
        self.assertEqual(raw['candidates'], [])
        raw = self.read('humanReplyTail')
        self.assertEqual(raw['candidates'], [])
        self.assertEqual(raw['skipped']['not_buyer'], 1)

    def test_observed_elapsed_notice_unmasks_buyer_but_never_skips_unknown_system_card(self):
        self.assertEqual(self.read('timeoutNotice')['candidates'][0]['message_id'], 'message-one')
        for mode in ('timeoutWithSystemCard', 'nearTimeoutNotice'):
            raw = self.read(mode)
            self.assertEqual(raw['candidates'], [])
            self.assertEqual(raw['skipped']['system_tail_unverified'], 1)
            self.assertIn('PENDING_SYSTEM_TAIL_UNVERIFIED', raw['diagnostics'])

    def test_unknown_system_card_tail_emits_bounded_card_reply_candidate(self):
        """系统卡尾会话（role-4，如『商品描述不符』平台卡）不成为回复候选，但
        输出会话级收尾候选（card_replies），供上层用轻量收尾语兜底——保证每个
        会话最后一条是客服发出。message_id 指向最后一条买家消息（聚焦锚点）。"""
        raw = self.read('timeoutWithSystemCard')
        self.assertEqual(raw['candidates'], [])
        self.assertEqual(raw['card_replies'],
                         [{'conversation_id': 'conv-one', 'buyer_id': 'buyer-one', 'message_id': 'message-one'}])
        # 普通买家消息尾不产生收尾候选。
        self.assertEqual(self.read('valid')['card_replies'], [])
        # 无买家消息的纯系统卡尾（如商品浏览卡）不产生收尾候选：没有买家
        # 交互，收尾语无处可发。
        self.assertEqual(self.read('unknownCardTail')['card_replies'], [])

    def test_after_sales_assistant_card_tail_emits_signoff_candidate(self):
        """售后小助手自动同意申请（role-4 平台文本卡，不匹配白名单，走
        未识别系统卡路径）也计入飞鸽回复率考核：有买家锚点时必须产出
        收尾候选（card_replies），否则该会话永远显示「等待回复」。"""
        raw = self.read('afterSalesAssistantTail')
        self.assertEqual(raw['candidates'], [])
        self.assertEqual(raw['card_replies'],
                         [{'conversation_id': 'conv-one', 'buyer_id': 'buyer-one', 'message_id': 'message-one'}])
        # 浏览类通知（买家主动行为）即使有买家锚点也不收尾。
        self.assertEqual(self.read('unknownCardTail')['card_replies'], [])
        self.assertEqual(self.read('unknownTextTail')['card_replies'], [])

    def test_role3_warning_card_tail_emits_signoff_candidate(self):
        """role-3 平台服务态度预警卡（type=1005）封尾盖住买家消息：会话此前
        永不成为候选而积压（2026-11-14 实测 81 分钟/1 小时未回，越积压越预
        警）。与 role-4 同构：有买家锚点时输出收尾候选（card_replies），AI
        不对系统卡生成内容。缺角色的平台预警文本（noRoleTextTail）保持排除。"""
        raw = self.read('warningRole3Tail')
        self.assertEqual(raw['candidates'], [])
        self.assertEqual(raw['card_replies'],
                         [{'conversation_id': 'conv-one', 'buyer_id': 'buyer-one', 'message_id': 'message-one'}])
        # 缺角色的预警文本不满足 role-3+type-1005 条件，保持排除。
        self.assertEqual(self.read('noRoleTextTail')['card_replies'], [])

    def test_snapshot_hole_falls_back_to_buyer_message_instead_of_walk(self):
        """MobX 快照 data 偶发空洞（'walk' 曾把会话永久排除在候选之外）：
        向上回退必须找到买家消息并正常产出候选。"""
        raw = self.read('walkHoleTail')
        self.assertEqual(raw['candidates'], [{'shop_id': 'shop-one', 'buyer_id': 'buyer-one',
            'conversation_id': 'conv-one', 'message_id': 'message-one'}])

    def test_human_reply_tail_is_collected_with_server_id_and_text(self):
        """2026-11-14 人工回复学习闭环：客服（role-2）尾消息输出 serverId+
        文本到 human_replies（判别与入库在桥），不进入 AI 候选。"""
        raw = self.read('humanReplyTail')
        self.assertEqual(raw['candidates'], [])
        self.assertEqual(raw['human_replies'], [{'conversation_id': 'conv-one',
            'message_id': 'human-server-1', 'content': '人工已为您处理售后问题'}])
        # 老客户端契约：human_replies 与其他扩展字段一样不暴露。
        self.assertNotIn('human_replies', self.read('humanReplyTail', extended=False))

    def test_unknown_system_tail_records_bounded_template_descriptor(self):
        raw = self.read('unknownCardTail')
        self.assertEqual(raw['candidates'], [])
        self.assertEqual(raw['skipped']['system_tail_unverified'], 1)
        self.assertEqual(raw['system_cards'],
                         [{'t': 'card', 'scene': 'product_browse_other', 'tpl': 'pigeon_browse_card'}])

    def test_fullwidth_bracket_card_variant_is_a_known_notice(self):
        raw = self.read('wideCardTail')
        self.assertEqual(len(raw['candidates']), 1)
        self.assertEqual(raw['candidates'][0]['message_id'], 'message-one')
        self.assertEqual(raw['skipped']['system_tail_unverified'], 0)
        raw = self.read('unknownTextTail')
        self.assertEqual(raw['skipped']['system_tail_unverified'], 1)
        self.assertEqual(raw['system_cards'], [{'t': 'text', 'head': '消费者刚刚查看了商品69312675350576'}])

    def test_observed_product_browse_notice_unmasks_buyer_tail_only(self):
        """2026-11-10 实测：尾部“消费者正在查看了商品{sku}”系统卡（role 4）曾把
        下方未回复的买家消息封在 system_tail_unverified 里数小时。"""
        self.assertEqual(self.read('productBrowseTail')['candidates'][0]['message_id'], 'message-one')
        # 卡片下面没有买家业务消息时，绝不把系统卡本身当候选。
        raw = self.read('productBrowseOnly')
        self.assertEqual(raw['candidates'], [])

    def test_product_browse_notice_variants_stay_whitelisted(self):
        """2026-11-11 实测（“用户正在查看商品”）之后同族变体一起泛化：
        (消费者|用户)×(查看|浏览)×了?×(商品|订单) 都不得再封买家消息。"""
        self.assertEqual(self.read('productBrowseTextTail')['candidates'][0]['message_id'], 'message-one')

    def test_after_sales_auto_agree_notice_stays_whitelisted(self):
        """2026-11-11 实测：“因买家已有效举证…系统自动同意买家退款”平台通知
        （role 4）不得封住下方的买家消息。"""
        self.assertEqual(self.read('afterSalesAutoAgreeTail')['candidates'][0]['message_id'], 'message-one')

    def test_refund_result_text_and_assist_warning_card_stay_whitelisted(self):
        """2026-11-11 实测：“同意退款，退款成功”文本通知与
        assist_solution_warning_tip/pigeon_system_card 模板卡（role 4）均为
        事件通知，不得封住下方的买家消息。"""
        self.assertEqual(self.read('refundResultTail')['candidates'][0]['message_id'], 'message-one')
        self.assertEqual(self.read('assistWarningCardTail')['candidates'][0]['message_id'], 'message-one')

    def test_exact_freight_guarantee_card_and_elapsed_notice_unmask_only_buyer_tail(self):
        for mode in ('freightTail', 'freightWithTimeout'):
            raw = self.read(mode)
            self.assertEqual([row['message_id'] for row in raw['candidates']], ['message-one'])
            self.assertEqual(raw['diagnostics'], [])

    def test_freight_notice_requires_every_observed_field_bounded_json_and_current_signature(self):
        for mode in ('freightWrongScene','freightWrongTemplate','freightWrongEntity','freightWrongExtType',
                     'freightWrongImRole','freightWrongSystemHint','freightWrongUnread','freightOversized',
                     'freightInvalidJson','freightHeaderObject','freightHeaderAccessor','freightRole1','freightMutatedHeader'):
            with self.subTest(mode=mode):
                raw = self.read(mode)
                self.assertEqual(raw['candidates'], [])
                if mode == 'freightMutatedHeader':
                    self.assertEqual(raw['status'], 'UNVERIFIED')

    def test_dirty_computing_or_accessor_latest_never_evaluates(self):
        for mode in ("dirty", "computing", "computedAccessor"):
            with self.subTest(mode=mode):
                self.assertEqual(self.read(mode)["candidates"], [])

    def test_account_closed_other_agent_and_cache_pulling_block_candidates(self):
        for mode in ("account", "closed", "otherAgent", "pulling"):
            with self.subTest(mode=mode):
                self.assertEqual(self.read(mode)["candidates"], [])

    def test_initialized_empty_map_does_not_require_unhydrated_message_groups(self):
        raw = self.read("unhydratedGroups", count=0)
        self.assertEqual((raw["status"], raw["total_count"], raw["scanned_count"]), ("READ", 0, 0))
        self.assertEqual(raw["diagnostics"], [])
        for mode, count in (("unhydratedGroups", 1), ("unhydratedGroupsInvalid", 0),
                            ("unhydratedGroupsLoading", 0)):
            with self.subTest(mode=mode, count=count):
                raw = self.read(mode, count=count)
                self.assertEqual(raw["status"], "UNVERIFIED")
                self.assertIn("PENDING_CACHE_NOT_READY", raw["diagnostics"])

    def test_closed_sessions_with_buyer_tails_leave_stuck_marks(self):
        """平台超时关闭/他人接待的会话仍出现在“当前会话”并计入回复率；
        尾部仍是买家消息（平台可见未回）时必须留下标记供积压排查。"""
        self.assertEqual(self.read("closed")["stuck"], [{"c": "conv-one", "s": "closed"}])
        self.assertEqual(self.read("otherAgent")["stuck"], [{"c": "conv-one", "s": "chatting"}])
        self.assertEqual(self.read("closed")["closed_conversations"], ["conv-one"])
        self.assertEqual(self.read("otherAgent")["closed_conversations"], [])
        self.assertNotIn("closed_conversations", self.read("closed", observe_closed=False))
        for mode in ("account", "pulling"):
            with self.subTest(mode=mode):
                raw = self.read(mode)
                self.assertEqual(raw["stuck"], [])
                self.assertEqual(raw["closed_conversations"], [])

    def test_roleless_platform_text_tail_is_skipped_and_recorded(self):
        """缺 sender_role 的平台文本（如“服务态度预警”）曾把整条会话封在
        message_unverified 里数小时：现在走查跳过它并留痕（头 16 字），
        下方的买家消息重新成为候选。"""
        raw = self.read("noRoleTextTail")
        self.assertEqual(len(raw["candidates"]), 1)
        self.assertEqual(raw["candidates"][0]["message_id"], "message-one")
        self.assertEqual(raw["skipped"]["message_unverified"], 0)
        self.assertEqual(raw["system_cards"], [{"t": "text", "head": "本会话涉及服务态度问题，请及时回复以避免进一步升"}])

    def test_duplicated_notice_model_no_longer_strands_the_conversation(self):
        """平台把同一张通知模型插入尾部两次时，“恰好一次”校验曾让会话
        永远 latest_unverified。改为至少一次+逐位置稳定性复核。"""
        raw = self.read("duplicateNoticeTail")
        self.assertEqual(len(raw["candidates"]), 1)
        self.assertEqual(raw["candidates"][0]["message_id"], "message-one")
        self.assertEqual(raw["skipped"]["latest_unverified"], 0)

    def test_stale_anchor_no_longer_strands_the_conversation(self):
        """预览锚点指向比尾部更早的通知（尾部还有后到的买家消息）时，
        锚点失配只记录、不再否决——走查落点仍是最后一条业务消息。"""
        raw = self.read("staleAnchorTail")
        self.assertEqual(len(raw["candidates"]), 1)
        self.assertEqual(raw["candidates"][0]["message_id"], "message-two")

    def test_rehydrated_anchor_instance_is_matched_by_message_identity(self):
        """'anchor' 卡死 5 小时的根因：页面重水合后数组里是另一实例，
        对象身份 === 永远失败。预览锚点须按 会话ID+服务端ID 匹配。"""
        raw = self.read("rehydratedAnchorTail")
        self.assertEqual(len(raw["candidates"]), 1)
        self.assertEqual(raw["candidates"][0]["message_id"], "message-one")
        self.assertEqual(raw["skipped"]["latest_unverified"], 0)

    def test_walk_failure_reason_codes_reach_the_watchdog(self):
        raw = self.read("noRoleTextTail")
        # 该夹具落在 message_unverified（有角色检查），不产生 walk 行。
        self.assertTrue(all(row["r"] != "walk" for row in raw["watchdog"]))

    def test_direction_buyer_text_fake_and_shop_are_all_required(self):
        for mode in ("buyer", "outbound", "fake", "media", "wrongShop", "bizAccessor"):
            with self.subTest(mode=mode):
                self.assertEqual(self.read(mode)["candidates"], [])

    def test_both_security_namespaces_missing_falls_back_to_model_identity(self):
        """历史买家消息可能两个 security 命名空间都缺失（实测馨之蔓等店的
        较早消息曾被误判卡死）；此时回退到已强制校验的 model 层
        conversationId 作为归属证据，放行为候选。敌意形态仍必拒。"""
        self.assertEqual(len(self.read("bothMissing")["candidates"]), 1)

    def test_official_single_present_namespace_is_exact_and_missing_is_not_an_accessor(self):
        for mode in ("missingBiz", "missingSecurity"):
            with self.subTest(mode=mode):
                self.assertEqual(len(self.read(mode)["candidates"]), 1)

    def test_empty_sender_requires_exact_official_security_sender(self):
        self.assertEqual(len(self.read('secureSenderValid')['candidates']), 1)
        for mode in ('secureSenderMissing', 'secureSenderWrong', 'secureSenderAccessor', 'secureSenderConflict',
                     'secureSenderNull', 'secureSenderUndefined'):
            with self.subTest(mode=mode):
                self.assertEqual(self.read(mode)['candidates'], [])

    def test_official_unread_with_missing_sender_proof_is_visible_for_human_review(self):
        raw = self.read("senderReview", message_evidence_details=True)
        self.assertEqual(raw["candidates"], [])
        self.assertEqual(raw["watchdog"], [{
            "c": "conv-one", "r": "1", "t": "1000", "h": "买家身份待核验", "m": "message-one",
        }])
        self.assertIn("PENDING_MESSAGE_SENDER_UNVERIFIED", raw["diagnostics"])
        self.assertEqual(self.read("senderReview")["watchdog"], [])

        for mode in ("senderReviewNoSignal", "senderReviewConflict", "senderReviewWrongScope",
                     "senderReviewWrongShop", "senderReviewSystem"):
            with self.subTest(mode=mode):
                blocked = self.read(mode, message_evidence_details=True)
                self.assertEqual(blocked["watchdog"], [])
                self.assertEqual(blocked["candidates"], [])

        recovered = self.read("senderReviewSecure", message_evidence_details=True)
        self.assertEqual(recovered["watchdog"], [])
        self.assertEqual([row["message_id"] for row in recovered["candidates"]], ["message-one"])

    def test_same_server_or_client_ambiguity_is_not_resolved_by_content(self):
        for mode in ("duplicateServer", "duplicateClient"):
            with self.subTest(mode=mode):
                self.assertEqual(self.read(mode)["candidates"], [])

    def test_account_callback_replacement_and_message_mutation_are_rechecked(self):
        for mode in ("rootChange", "bodyChange"):
            with self.subTest(mode=mode):
                self.assertEqual(self.read(mode)["candidates"], [])

    def test_operation_budget_returns_no_partial_candidates(self):
        raw = self.read(source=SOURCE.replace("ops:300000", "ops:2"))
        self.assertEqual(raw["candidates"], [])
        self.assertIn("PENDING_BUDGET_EXCEEDED", raw["diagnostics"])

    def test_zero_small_and_large_maps_report_bounded_group_pagination(self):
        for count in (0, 1, 7, 32, 40):
            with self.subTest(count=count):
                raw = self.read(count=count)
                self.assertEqual(raw["status"], "READ")
                self.assertEqual(raw["scanned_count"], min(32, count))
                self.assertEqual(len(raw["candidates"]), min(32, count))
                self.assertEqual(raw["next_cursor"], 32 if count > 32 else 0)

    def test_later_page_reaches_pending_after_first_32_persistent_blockers(self):
        head = self.read(count=40, blocked=32)
        self.assertEqual(head["scanned_count"], 32)
        self.assertEqual(head["candidates"], [])
        self.assertEqual(head["next_cursor"], 32)
        tail = self.read(count=40, blocked=32, cursor=head["next_cursor"])
        self.assertEqual(tail["scanned_count"], 8)
        self.assertEqual(tail["next_cursor"], 0)
        self.assertEqual([r["conversation_id"] for r in tail["candidates"]],
                         ["conv-" + str(i) for i in range(32, 40)])

    def test_size_change_normalizes_cursor_and_each_batch_rechecks_current_state(self):
        raw = self.read(count=5, cursor=32)
        self.assertEqual(raw["scanned_count"], 3)
        self.assertEqual(raw["next_cursor"], 0)
        self.assertEqual([r["conversation_id"] for r in raw["candidates"]], ["conv-2", "conv-3", "conv-4"])
        closed = self.read(count=5, cursor=32, blocked=5)
        self.assertEqual(closed["scanned_count"], 3)
        self.assertEqual(closed["candidates"], [])

    def test_cursor_is_non_business_integer_and_invalid_values_do_not_read(self):
        for cursor in (-1, 1000000, True, "32", 1.5):
            with self.subTest(cursor=cursor):
                raw = self.read(count=40, cursor=cursor)
                self.assertEqual(raw["status"], "UNVERIFIED")
                self.assertEqual(raw["candidates"], [])
                self.assertEqual(raw["scanned_count"], 0)

    def test_later_batch_still_rejects_root_or_account_changes_without_partial_candidates(self):
        for mode in ("rootChange", "account"):
            with self.subTest(mode=mode):
                raw = self.read(mode, count=40, cursor=32)
                self.assertEqual(raw["status"], "UNVERIFIED")
                self.assertEqual(raw["candidates"], [])
                self.assertEqual(raw["next_cursor"], 0)

    def test_more_than_256_cached_conversations_reach_last_unanswered_without_reset(self):
        cursor, seen, scanned = 0, [], 0
        for _ in range(10):
            raw = self.read(count=300, blocked=299, cursor=cursor)
            self.assertEqual(raw["status"], "READ")
            self.assertEqual(raw["total_count"], 300)
            self.assertLessEqual(raw["scanned_count"], 32)
            scanned += raw["scanned_count"]
            seen.extend(row["message_id"] for row in raw["candidates"])
            cursor = raw["next_cursor"]
        self.assertEqual((scanned, cursor, seen), (300, 0, ["message-299"]))

    def test_large_native_seek_does_not_consume_the_current_page_proof_budget(self):
        raw = self.read(count=10000, cursor=9984, blocked=9999)
        self.assertEqual((raw["status"], raw["scanned_count"], raw["next_cursor"]), ("READ", 16, 0))
        self.assertEqual([row["message_id"] for row in raw["candidates"]], ["message-9999"])

    def test_dirty_latest_counts_partial_coverage_without_discarding_other_buyer(self):
        raw = self.read("dirty", count=2)
        self.assertEqual(raw["status"], "READ")
        self.assertEqual(raw["skipped"]["latest_unverified"], 1)
        self.assertEqual(raw["diagnostics"], ["PENDING_LATEST_UNVERIFIED"])
        self.assertEqual([row["message_id"] for row in raw["candidates"]], ["message-1"])
        self.assertEqual(sum(raw["skipped"].values()) + len(raw["candidates"]), raw["scanned_count"])

    def test_one_oversized_history_does_not_block_other_verified_conversations(self):
        raw = self.read("largeHistory", count=2)
        self.assertEqual(raw["status"], "READ")
        self.assertEqual(raw["skipped"]["history_limit"], 1)
        self.assertEqual(raw["diagnostics"], ["PENDING_HISTORY_LIMIT"])
        self.assertEqual([row["message_id"] for row in raw["candidates"]], ["message-1"])

    def test_dense_history_page_continues_through_every_loaded_conversation(self):
        seen = []
        cursor = 0
        for _ in range(6):
            raw = self.read("denseHistoryPage", count=6, cursor=cursor)
            self.assertEqual(raw["status"], "READ", raw["diagnostics"])
            self.assertEqual(raw["scanned_count"], len(raw["candidates"]))
            self.assertEqual(raw["total_count"], 6)
            seen.extend(row["message_id"] for row in raw["candidates"])
            cursor = raw["next_cursor"]
            if cursor == 0:
                break
        self.assertEqual((cursor, seen), (0, ["message-one"] + [f"message-{i}" for i in range(1, 6)]))

    def test_old_client_without_capability_keeps_exact_result_shape_and_codes(self):
        fields = {"schema_version", "platform", "source", "readonly", "can_send", "status",
            "account_verified", "document_matches", "candidates", "diagnostics", "next_cursor", "scanned_count"}
        for mode in ("valid", "dirty", "media", "wrongShop", "account", "pulling"):
            with self.subTest(mode=mode):
                raw = self.read(mode, extended=False)
                self.assertEqual(set(raw), fields)
                self.assertLessEqual(set(raw["diagnostics"]), {"PENDING_ACCOUNT_UNVERIFIED", "PENDING_CACHE_NOT_READY",
                    "PENDING_LATEST_UNVERIFIED", "PENDING_BATCH_LIMIT", "PENDING_BUDGET_EXCEEDED", "PENDING_STATE_CHANGED"})
        self.assertEqual(self.read("valid", extended=False)["status"], "READ")
        self.assertEqual(self.read("dirty", extended=False)["diagnostics"], ["PENDING_LATEST_UNVERIFIED"])
        self.assertEqual(self.read(count=300, extended=False)["status"], "UNVERIFIED")
        self.assertEqual(self.read(count=300)["status"], "READ")
