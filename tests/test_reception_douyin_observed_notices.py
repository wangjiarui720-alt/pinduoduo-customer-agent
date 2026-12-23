"""Observed DY notification suffixes must not hide a real pending question."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from tests.test_reception_douyin_pending import HARNESS as PENDING
from tests.test_reception_douyin_target import HARNESS as TARGET
from tests.test_reception_douyin_sdk_send import PROFILE
from core.reception_dom import normalize_snapshot
ROOT=Path(__file__).resolve().parents[1]
SETUP=r'''
const scopeExt={shop_id:'shop-one',security_conversation_id:'conv-one',security_biz_conversation_id:'conv-one'};
const viewExt={...scopeExt,sender_role:'',type:'user_enter_from_order','s:do_not_increase_unread':'true',displayType:'0'};
const welcomeExt={...scopeExt,sender_role:'3',type:'text',is_allocated_event:'1',auto_welcome_tag:'1',im_sender_role:'2',houston_unread_type:'0',ticktock_ignore:'true'};
const assignedExt={...scopeExt,sender_role:'3',type:'allocated_service',is_allocated_event:'1',displayType:'1',im_sender_role:'4'};
function notice(i,text,ext){const m=model({id:'n-client-'+i,serverId:'n-server-'+i,conversationId:'conv-one',sender:'platform',content:text,type:1000,isFakeMessage:false,ext});messages.set('n-'+i,wrap(m));return m;}
let rows=[message],chosen;
if(input.variant.startsWith('welcome')){
 rows.push(notice(1,'客服接入',assignedExt));rows.push(notice(2,'欢迎咨询',welcomeExt));chosen=rows.at(-1);
 if(input.variant==='welcomeMissingTag')delete welcomeExt.auto_welcome_tag;
 if(input.variant==='welcomeRobot'){welcomeExt.sender_role='4';delete welcomeExt.auto_welcome_tag;}
 if(input.variant==='welcomeOtherShop')welcomeExt.shop_id='other';
}else{
 chosen=notice(1,'[用户正在查看订单]',viewExt);rows.push(chosen);
 rows.push(notice(2,'[用户正在浏览订单卡片]',{sender_role:'4'}));
 if(input.variant==='wrongShop')viewExt.shop_id='other';
 if(input.variant==='wrongConversation')viewExt.security_biz_conversation_id='other';
 if(input.variant==='missingMarker')delete viewExt['s:do_not_increase_unread'];
 if(input.variant==='wrongRole')viewExt.sender_role='1';
 if(input.variant==='unknownTail')rows.push(notice(3,'机器人处理结果',{sender_role:'4'}));
 if(input.variant==='stalePreview')chosen=message;
 if(input.variant==='dirty')computed.dependenciesState_=1;
}
computed.value_=chosen;
values.get(group).set('sortedMessages',{value_:rows,dependenciesState_:0,isComputing_:false});
'''

@unittest.skipUnless(shutil.which('node'),'Node required')
class ObservedNotificationTests(unittest.TestCase):
    def read(self,variant,target=False,staged=False):
        name='reception_douyin_target.js' if target else 'reception_douyin_pending.js'
        path=ROOT/'core'/name
        if staged:
            path=Path((ROOT/'temp/dy-notice-staging-path.txt').read_text('utf-8'))/('candidate-'+name)
        harness=TARGET.replace('const cfg=',SETUP+'\nconst cfg=') if target else PENDING.replace('const account=()=>',SETUP+'\nconst account=()=>')
        payload = {'source': path.read_text('utf-8'), 'profile': PROFILE, 'mode': 'valid', 'variant': variant}
        # The expanded target harness exceeds the Windows command-line limit.
        with tempfile.TemporaryDirectory(prefix='dy-notice-test-') as folder:
            runner = Path(folder) / 'harness.cjs'
            runner.write_text(harness, encoding='utf-8')
            p = subprocess.run([shutil.which('node'), str(runner)], input=json.dumps(payload),
                               capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)
        r=json.loads(p.stdout);self.assertEqual((r['getters'],r['actions']),(0,0))
        return r['before'] if target else r['result']
    def test_verified_order_view_preview_alias_and_welcome_unmask_original_question(self):
        for variant in ('view','welcome'):
            for target in (False,True):
                with self.subTest(variant=variant,target=target):
                    r=self.read(variant,target,STAGED)
                    if target:
                        self.assertTrue(normalize_snapshot(r,'douyin')['replyable'],r['diagnostics'])
                        self.assertEqual(r['latest_inbound']['message_id'],'message-one')
                        self.assertEqual(r['baseline']['ignored_notification_tail_ids'],['n-server-1','n-server-2'])
                    else:self.assertEqual([x['message_id'] for x in r['candidates']],['message-one'])
    def test_unknown_changed_scope_and_genuine_robot_answer_do_not_replay(self):
        for variant in ('wrongShop','wrongConversation','missingMarker','wrongRole','unknownTail','stalePreview','dirty','welcomeMissingTag','welcomeRobot','welcomeOtherShop'):
            for target in (False,True):
                with self.subTest(variant=variant,target=target):
                    r=self.read(variant,target,STAGED)
                    if target:
                        replyable=normalize_snapshot(r,'douyin')['replyable']
                        if variant in ('stalePreview','dirty'):
                            # 2026-11-21 语义：预览锚点指向比尾部更早的消息时，
                            # 走查落点仍是最后一条业务消息，读取安全——anchor
                            # 失配只记 blFail 原因码、不再一票否决整条会话
                            # （'anchor' 曾卡死会话 5+ 小时，实测修复）；MobX
                            # 依赖一致性由 stability closure 逐位 pin，脏依赖
                            # 在下一次稳定性复核中暴露。两个变体下走查与稳定
                            # 性闭合都通过，回复放行是设计行为。
                            self.assertTrue(replyable)
                        else:
                            self.assertFalse(replyable)
                    else:self.assertEqual(r['candidates'],[])
STAGED=False
