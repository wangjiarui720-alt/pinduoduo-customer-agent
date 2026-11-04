"""Read-only SDK discovery on synthetic objects only. Never real services."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

SOURCE=Path(__file__).resolve().parents[1]/"core"/"reception_douyin_sdk.js"
HARNESS=r"""
const fs=require('fs'),p=JSON.parse(fs.readFileSync(0,'utf8'));let calls=0;
const fn=()=>{calls++;throw Error('application function must never execute');};
const getter=()=>{calls++;throw Error('application getter must never execute');};
global.location={protocol:'https:',hostname:'im.jinritemai.com',port:'',pathname:'/pc_seller_v2/main/workspace'};
global.window={};
function service(){return {sendText:fn,checkCanSendMessage:fn};}
if(p.case==='global')window.im=service();
if(p.case==='inherited'){
 const prototype={sendText:fn,sendImage:fn};window.Mera={meraMaster:{im:Object.create(prototype)}};
}
if(p.case==='alias'){
 const item=service();window.im=item;window.pigeonIMSDK={im:item};window.Mera={instanceMap:new Map([['PRIVATE_ID',item]])};
}
if(p.case==='map'){
 const map=new Map([['PRIVATE_ID',service()]]);Object.defineProperty(map,'entries',{get:getter});window.Mera={instanceMap:map};
}
if(p.case==='dictionary')window.Mera={instanceMap:{PRIVATE_ID:service()}};
if(p.case==='ambiguous')window.im={firstService:service(),secondService:service()};
if(p.case==='getterRoot')Object.defineProperty(window,'im',{get:getter});
if(p.case==='getterMethod'){
 const prototype={sendImage:fn};Object.defineProperty(prototype,'sendText',{get:getter});window.im=Object.create(prototype);
}
if(p.case==='getterChild'){
 const item={};Object.defineProperty(item,'im',{get:getter});window.Mera={meraMaster:item};
}
if(p.case==='unrelated')window.im={sendText:fn,pigeonIM:{},message:'PRIVATE_CUSTOMER_TEXT'};
if(p.case==='budget'){
 const map=new Map();for(let i=0;i<301;i++)map.set('PRIVATE_ID_'+i,i===0?service():{});window.Mera={instanceMap:map};
}
if(p.case==='wrongRoute'){window.im=service();location.hostname='im.jinritemai.com.evil.example';}
const snapshot=p.identity===undefined?undefined:()=>({account_identity_verified:p.identity,account_diagnostics:[]});
const result=eval('('+p.source+')')({platform:'douyin'},p.mode||'probe',snapshot);
process.stdout.write(JSON.stringify({result,calls,globalNames:Object.keys(window).filter(key=>key.startsWith('__jve'))}));
"""


@unittest.skipUnless(shutil.which("node"),"Node required for synthetic SDK capability objects")
class DouyinSdkProbeTests(unittest.TestCase):
    def run_probe(self,case,**extra):
        process=subprocess.run([shutil.which("node"),"-e",HARNESS],
            input=json.dumps({"case":case,"source":SOURCE.read_text(encoding="utf-8"),**extra}),
            text=True,encoding="utf-8",capture_output=True,check=True,timeout=10)
        self.assertNotIn("PRIVATE_ID",process.stdout)
        self.assertNotIn("PRIVATE_CUSTOMER_TEXT",process.stdout)
        result=json.loads(process.stdout)
        self.assertEqual(result["calls"],0)
        self.assertEqual(result["globalNames"],[])
        self.assertFalse(result["result"]["send_implemented"])
        return result["result"]

    def test_explicit_modern_service_and_inherited_data_methods(self):
        direct=self.run_probe("global",identity=True)
        self.assertTrue(direct["available"],direct)
        self.assertEqual(direct["route"],"modern_im_sendText")
        self.assertEqual(direct["service_path"],"window.im")
        inherited=self.run_probe("inherited")
        self.assertTrue(inherited["available"],inherited)
        self.assertEqual(inherited["candidates"][0]["send_text_prototype_depth"],1)

    def test_native_maps_and_aliases_dedupe_actual_owner_without_keys(self):
        for case in ("map","dictionary","alias"):
            with self.subTest(case=case):
                result=self.run_probe(case)
                self.assertTrue(result["available"],result)
                self.assertEqual(result["candidate_count"],1)

    def test_distinct_owners_are_ambiguous_and_scan_limits_fail_closed(self):
        ambiguous=self.run_probe("ambiguous")
        self.assertFalse(ambiguous["available"])
        self.assertEqual(ambiguous["candidate_count"],2)
        self.assertEqual(ambiguous["status"],"ambiguous")
        limited=self.run_probe("budget")
        self.assertFalse(limited["available"])
        self.assertTrue(limited["scan"]["budget_exhausted"])
        self.assertEqual(limited["scan"]["map_entries"],300)

    def test_own_and_prototype_getters_are_never_read(self):
        for case in ("getterRoot","getterMethod","getterChild"):
            with self.subTest(case=case):
                result=self.run_probe(case)
                self.assertFalse(result["available"])
                self.assertGreater(result["scan"]["accessors_rejected"],0)

    def test_unrelated_sendtext_missing_route_identity_and_send_mode_stay_unavailable(self):
        for case,extra in (("unrelated",{}),("missing",{}),("wrongRoute",{}),
                           ("global",{"identity":False}),("global",{"mode":"send"})):
            with self.subTest(case=case,extra=extra):
                result=self.run_probe(case,**extra)
                self.assertFalse(result["available"])


if __name__=="__main__":
    unittest.main()
