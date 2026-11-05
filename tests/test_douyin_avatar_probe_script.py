"""Synthetic page and network only; no logo value is returned by the probe."""
import json
import shutil
import subprocess
import unittest
from ui.douyin_avatar_probe_script import SOURCE

NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'Node is required for the isolated JavaScript test')
class DouyinAvatarProbeScriptTests(unittest.TestCase):
    def test_classification_and_identity_guards(self):
        program = r'''
const fn=eval('('+JSON.parse(process.argv[1])+')');let mode=process.argv[2];
const extract=mode.startsWith('extract-');if(extract)mode=mode.slice(8);
const realSetTimeout=global.setTimeout;
global.setTimeout=(cb,ms,...args)=>realSetTimeout(cb,mode==='timeout' && ms===8000?5:ms,...args);
global.window=globalThis;
global.location={protocol:'https:',hostname:'im.jinritemai.com',port:'',pathname:'/pc_seller_v2/main/workspace',href:'https://im.jinritemai.com/pc_seller_v2/main/workspace'};
const mobx=Symbol('mobx');
function model(values){let o={};o[mobx]={values_:new Map(Object.entries(values).map(([k,v])=>[k,{value_:{storedValue:v}}]))};return o;}
const shop=model({id:'shop-A'}),self=model({id:'user-A',loginExpired:false,networkError:false});
window.__monaGlobalStore={data:{initContextData:{Store:{instance:model({shopInfo:shop,selfInfo:self})}}}};
const cfg={nonce:'a'.repeat(32),session_id:'b'.repeat(32),shop_id:'shop-A',user_id:'user-A',page_url:location.href,document_epoch:''};
if(extract) cfg.mode='extract';
let calls=0;const secret='https://cdn.byteimg.com/private-image?secret=do-not-leak';
global.fetch=async(url,opts)=>{calls++;if(mode==='timeout')return new Promise(()=>{});let data={ShopId:mode==='shop-mismatch'?'wrong':'shop-A',ToutiaoId:mode==='user-mismatch'?'wrong':'user-A'};
if(mode==='empty')data.ShopLogo='';if(mode==='http')data.ShopLogo='http://cdn.byteimg.com/x';if(mode==='known')data.ShopLogo=secret;if(mode==='other')data.ShopLogo='https://example.invalid/private';
const hosts={'douyinpic':'douyinpic.com','byteimg':'byteimg.com','jinritemai':'jinritemai.com','snssdk':'snssdk.com','douyin':'douyin.com','ecombdimg':'ecombdimg.com','spoof':'byteimg.com.example.invalid'};
if(hosts[mode]) data.ShopLogo='https://img.'+hosts[mode]+'/private-image?secret=do-not-leak';
if(mode==='credentials')data.ShopLogo='https://user@ecombdimg.com/a';
if(mode==='port')data.ShopLogo='https://ecombdimg.com:444/a';
let bytes=new TextEncoder().encode(JSON.stringify({code:0,data})),done=false;
return {ok:true,status:200,url,headers:{get:()=> 'application/json'},body:{getReader:()=>({read:async()=>{if(done)return {done:true};done=true;if(mode==='context-mismatch')shop[mobx].values_.get('id').value_.storedValue='other';return {done:false,value:bytes};},cancel:async()=>{}})}};};
const start=fn(cfg,'start');if(mode==='cancel')fn(cfg,'cancel');setTimeout(()=>{cfg.document_epoch=start.document_epoch;const result=fn(cfg,'read');console.log(JSON.stringify({start,result,calls}));fn(cfg,'cancel');},30);
'''
        expected={'missing':'MISSING','empty':'EMPTY','http':'NON_HTTPS',
                  'known':'HTTPS_BYTEIMG','other':'HTTPS_OTHER',
                  'douyinpic':'HTTPS_DOUYINPIC','byteimg':'HTTPS_BYTEIMG','jinritemai':'HTTPS_JINRITEMAI',
                  'snssdk':'HTTPS_SNSSDK','douyin':'HTTPS_DOUYIN','ecombdimg':'HTTPS_ECOMBDIMG',
                  'spoof':'HTTPS_OTHER',
                  'shop-mismatch':None,'user-mismatch':None,'context-mismatch':None,'cancel':None,'timeout':None}
        for mode, classification in expected.items():
            with self.subTest(mode=mode):
                completed=subprocess.run([NODE,'-e',program,json.dumps(SOURCE),mode],capture_output=True,text=True,encoding='utf8',timeout=5,check=True)
                result=json.loads(completed.stdout)
                self.assertEqual(result['start']['status'],'STARTED')
                self.assertEqual(result['calls'],1)
                self.assertEqual(result['result']['status'],'READY' if classification else 'BLOCKED')
                if mode=='timeout':self.assertEqual(result['result']['reason'],'DY_AVATAR_REQUEST_TIMEOUT')
                if classification:self.assertEqual(result['result']['classification'],classification)
                self.assertNotIn('private-image',completed.stdout)
                self.assertNotIn('secret=',completed.stdout)
                self.assertNotIn('shop-A',completed.stdout)
                self.assertNotIn('user-A',completed.stdout)

        for mode in ('extract-ecombdimg', 'extract-byteimg', 'extract-spoof', 'extract-http',
                     'extract-credentials', 'extract-port', 'extract-shop-mismatch',
                     'extract-user-mismatch', 'extract-context-mismatch', 'extract-cancel'):
            with self.subTest(mode=mode):
                completed=subprocess.run([NODE,'-e',program,json.dumps(SOURCE),mode],capture_output=True,
                                         text=True,encoding='utf8',timeout=5,check=True)
                result=json.loads(completed.stdout)['result']
                if mode=='extract-ecombdimg':
                    self.assertEqual(result['status'], 'READY')
                    self.assertTrue(result['logo_url'].startswith('https://img.ecombdimg.com/'))
                    self.assertNotIn('classification', result)
                else:
                    self.assertEqual(result['status'], 'BLOCKED')
                    self.assertNotIn('logo_url', result)
                self.assertNotIn('shop-A',completed.stdout)
                self.assertNotIn('user-A',completed.stdout)


if __name__ == '__main__': unittest.main()
