"""Native optimistic echoes never confirm without fresh official history."""
import json
import shutil
import subprocess
import unittest

from core.reception_dom import build_pdd_confirmation_script, confirm_outbound
from tests import test_reception_pinduoduo_send_closure as fixtures


HARNESS = r"""
const p=JSON.parse(require('fs').readFileSync(0,'utf8'));
(async()=>{
 const e=p.expected,s=p.scenario;let calls=0,clicked=0,body=null;
 global.window={global_mall_id:e.identity.shop_id,uid:e.identity.operator_id};
 global.location={protocol:'https:',hostname:'mms.pinduoduo.com',port:'',pathname:'/chat-merchant/index.html'};
 global.performance={timeOrigin:1234567};
 let selected='conv';
 const row={className:'chat-item-box active',getAttribute:()=>selected+'-0-reply'};
 const sent={msg_id:'out-1',type:0,content:'AI reply',from:{role:'mall_cs',uid:'shop-actual-1',mall_id:'shop-actual-1',csid:'operator-name'},
   to:{role:'user',uid:'conv'},is_aut:0,manual_reply:1,ts:2000,pre_msg_id:'m1'};
 const inbound={msg_id:'m1',type:0,content:'hi',from:{role:'user',uid:'conv'},to:{role:'mall_cs',mall_id:'shop-actual-1'},ts:1000};
 if(e.baseline.latest_inbound_kind==='image'){inbound.type=1;inbound.content=e.baseline.latest_inbound_image_url;}
 const record={userInfo:{uid:'conv'},lastMessage:sent};
 const app={__vue__:{$store:{state:{chatList:[record]}}}};
 const otherRow={className:'chat-item-box active',getAttribute:()=>s==='different-selected-row'?'another-0-all':selected+'-0-all'};
 global.document={querySelector:q=>q==='#app'?app:null,querySelectorAll:q=>q==='.chat-item-box'?
   (['duplicate-selected-row','different-selected-row'].includes(s)?[row,otherRow]:[row]):[]};
 const attempt={status:'submitted',identity:e.identity,baseline:e.baseline,text:'AI reply',submitted_at:Date.now()};
 if(s==='qt-sorted-keys'){
   attempt.identity=Object.fromEntries(Object.entries(e.identity).reverse());
   attempt.baseline=Object.fromEntries(Object.entries(e.baseline).reverse());
 }
 window.__duoduo_pdd_send_attempts_v1__=new Map([['a'.repeat(32),attempt]]);
 if(s==='missing-attempt')window.__duoduo_pdd_send_attempts_v1__.clear();
 if(s==='ambiguous-attempt')window.__duoduo_pdd_send_attempts_v1__.set('b'.repeat(32),{...attempt});
 if(s==='expired')attempt.submitted_at-=21000;
 if(s==='delayed-history')attempt.submitted_at-=9000;
 if(s==='wrong-target')sent.to.uid='another';
 if(s==='robot')sent.is_aut=1;
 if(s==='cache-still-inbound')record.lastMessage=inbound;
 if(s==='partial-optimistic-cache')record.lastMessage={type:0,content:'AI reply',from:{role:'mall_cs'},to:{role:'user',uid:'conv'}};
 global.fetch=async(url,opts)=>{
  calls++;body=JSON.parse(opts.body);
  if(url!=='/plateau/chat/list'||body.data.cmd!=='list'||body.data.notUpdateUnreplyTs!==true)throw new Error('non-read request');
  const copy=JSON.parse(JSON.stringify(sent)),source=JSON.parse(JSON.stringify(inbound));
  if(s==='wrong-server-id')copy.msg_id='different';
  if(s==='old-server-id')copy.msg_id='m1';
  if(s==='missing-server-id')delete copy.msg_id;
  if(s==='wrong-content')copy.content='different';
  if(s==='wrong-history-shop')copy.from.mall_id='different';
  if(s==='wrong-source')source.content='different question';
  if(s==='image-changed')source.content+='?changed';
  if(s==='image-missing-link')copy.pre_msg_id='';
  if(s==='old-echo'){copy.pre_msg_id='older';copy.ts=500;}
  if(s==='string-timestamps'){copy.pre_msg_id='';copy.ts='2000';source.ts='1000';source.to={role:'mall_cs',uid:'shop-actual-1'};}
  if(s==='invalid-timestamps'){copy.pre_msg_id='';copy.ts='garbage';source.ts='1000';}
  if(s==='account-switch')window.uid='different';
  if(s==='customer-switch')selected='different';
  if(s==='new-inbound')record.lastMessage=inbound;
  const rows=s==='reordered'?[source,copy]:s==='missing-history'?[]:s==='duplicate-id'?[copy,copy,source]:[copy,source];
  return {status:s==='http-error'?403:200,json:async()=>({success:true,result:{response:'list',result:'ok',
    request_id:s==='wrong-request'?1:body.data.request_id,messages:rows}})};
 };
 const first=eval(p.script);
 await new Promise(resolve=>setImmediate(resolve));
 const final=eval(p.script);
 process.stdout.write(JSON.stringify({first,final,calls,clicked,body}));
})().catch(e=>{process.stderr.write(e.stack);process.exitCode=1;});
"""


@unittest.skipUnless(shutil.which('node'), 'Node required')
class PddOfficialHistoryTests(unittest.TestCase):
    def run_page(self, scenario):
        expected=fixtures.PddSendScriptTests()._expected()
        if scenario.startswith('image-'):
            url = 'https://chat-img.pddugc.com/synthetic.png'
            for message in (*expected['messages'], expected['latest_inbound'], expected['latest_message']):
                message.update(kind='image', text='[图片]', image_url=url)
            expected['baseline'].update(latest_inbound_kind='image', latest_inbound_text='[图片]',
                                       latest_inbound_image_url=url)
        script=build_pdd_confirmation_script(expected,'AI reply')
        result=subprocess.run([shutil.which('node'),'-e',HARNESS],input=json.dumps(dict(expected=expected,script=script,scenario=scenario)),
            text=True,encoding='utf-8',capture_output=True,check=True,timeout=8)
        return expected,json.loads(result.stdout)

    def test_only_fresh_history_can_confirm_new_native_outbound(self):
        expected,out=self.run_page('valid')
        self.assertFalse(confirm_outbound(out['first'],expected,'AI reply')['confirmed'])
        result=confirm_outbound(out['final'],expected,'AI reply')
        self.assertTrue(result['confirmed'])
        self.assertEqual(result['platform_message_id'],'out-1')
        self.assertEqual(out['calls'],1)

    def test_image_confirmation_requires_the_original_media_and_predecessor(self):
        for scenario in ('image-valid', 'image-changed', 'image-missing-link'):
            with self.subTest(scenario=scenario):
                expected, out = self.run_page(scenario)
                result = confirm_outbound(out['final'], expected, 'AI reply')
                self.assertEqual(result['confirmed'], scenario == 'image-valid')
                self.assertEqual(out['clicked'], 0)

    def test_delayed_official_history_still_confirms_once_within_twenty_seconds(self):
        expected,out=self.run_page('delayed-history')
        self.assertTrue(confirm_outbound(out['final'],expected,'AI reply')['confirmed'])
        self.assertEqual(out['calls'],1)
        self.assertEqual(out['clicked'],0)
        self.assertEqual(out['body']['data']['list']['with']['id'],'conv')
        self.assertEqual(out['clicked'],0)

    def test_native_echo_without_submitted_attempt_never_queries_or_confirms(self):
        for scenario in ('missing-attempt','ambiguous-attempt','expired','wrong-target','robot'):
            with self.subTest(scenario=scenario):
                expected,out=self.run_page(scenario)
                self.assertEqual(out['calls'],0)
                self.assertFalse(confirm_outbound(out['final'],expected,'AI reply')['confirmed'])

    def test_official_receipt_does_not_wait_for_optimistic_cache(self):
        for scenario in ('cache-still-inbound','partial-optimistic-cache','wrong-server-id'):
            with self.subTest(scenario=scenario):
                expected,out=self.run_page(scenario)
                result=confirm_outbound(out['final'],expected,'AI reply')
                self.assertTrue(result['confirmed'])
                self.assertEqual(result['platform_message_id'],'different' if scenario=='wrong-server-id' else 'out-1')
                self.assertEqual(out['calls'],1)

    def test_official_numeric_string_timestamps_and_inbound_shop_uid(self):
        expected,out=self.run_page('string-timestamps')
        self.assertTrue(confirm_outbound(out['final'],expected,'AI reply')['confirmed'])
        expected,out=self.run_page('invalid-timestamps')
        self.assertFalse(confirm_outbound(out['final'],expected,'AI reply')['confirmed'])

    def test_same_customer_in_two_tabs_is_one_target_but_mixed_targets_reject(self):
        expected,out=self.run_page('duplicate-selected-row')
        self.assertTrue(confirm_outbound(out['final'],expected,'AI reply')['confirmed'])
        expected,out=self.run_page('different-selected-row')
        self.assertEqual(out['calls'],0)
        self.assertFalse(confirm_outbound(out['final'],expected,'AI reply')['confirmed'])

    def test_qt_map_key_order_does_not_discard_a_matching_attempt(self):
        expected,out=self.run_page('qt-sorted-keys')
        self.assertTrue(confirm_outbound(out['final'],expected,'AI reply')['confirmed'])

    def test_changed_account_customer_or_new_inbound_rejects_late_result(self):
        for scenario in ('account-switch','customer-switch','new-inbound'):
            with self.subTest(scenario=scenario):
                expected,out=self.run_page(scenario)
                self.assertEqual(out['calls'],1)
                self.assertFalse(confirm_outbound(out['final'],expected,'AI reply')['confirmed'])

    def test_official_history_must_match_request_scope_ids_body_and_order(self):
        for scenario in ('http-error','wrong-request','old-server-id','missing-server-id','wrong-content','wrong-history-shop',
                         'wrong-source','old-echo','reordered','missing-history','duplicate-id'):
            with self.subTest(scenario=scenario):
                expected,out=self.run_page(scenario)
                self.assertFalse(confirm_outbound(out['final'],expected,'AI reply')['confirmed'])
                self.assertEqual(out['clicked'],0)

    def test_generic_dom_echo_cannot_bypass_history_requirement(self):
        expected,out=self.run_page('valid')
        out['final'].pop('delivery_evidence')
        self.assertFalse(confirm_outbound(out['final'],expected,'AI reply')['confirmed'])


if __name__=='__main__':
    unittest.main()
