import json
from pathlib import Path
import subprocess
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "core" / "reception_douyin_shop_label.js"
HARNESS = r"""
const fs=require('fs'),vm=require('vm');
const p=JSON.parse(fs.readFileSync(0,'utf8'));
const symbol=Symbol('mobx administration');
const model=fields=>({[symbol]:{values_:new Map(Object.entries(fields).map(([k,v])=>[k,{value_:{storedValue:v}}]))}});
const self=model({id:'operator-A',loginExpired:false,networkError:false});
const shop=model({id:'shop-A'}),root=model({selfInfo:self,shopInfo:shop});
const calls=[];let resolveFetch=null;
const body={code:0,data:{ShopId:'shop-A',ToutiaoId:'operator-A',SubToutiaoId:'different-namespace',ShopName:'官方衣服店'}};
if(p.body)Object.assign(body,p.body);
if(p.data)Object.assign(body.data,p.data);
if(p.nameGetter)Object.defineProperty(body.data,'ShopName',{get(){throw Error('getter must never run')}});
let response={ok:true,status:200,url:'https://pigeon.jinritemai.com/backstage/currentuser',
 headers:{get:()=>p.contentType||'application/json; charset=utf-8'},json:async()=>body};
if(p.response)Object.assign(response,p.response);
const sandbox={Map,Symbol,Object,Number,String,Array,RegExp,Promise,AbortController,setTimeout,clearTimeout,
 performance:{timeOrigin:123},location:{protocol:'https:',hostname:'im.jinritemai.com',port:'',
 pathname:'/pc_seller_v2/main/workspace',href:'https://im.jinritemai.com/pc_seller_v2/main/workspace'},
 window:{__monaGlobalStore:{data:{initContextData:{Store:{instance:root}}}}},
 fetch:async(url,options)=>{calls.push({url,method:options.method,mode:options.mode,credentials:options.credentials,
  redirect:options.redirect,cache:options.cache,headerKeys:Object.keys(options.headers||{})});
  if(p.reject)throw Error('PRIVATE_COOKIE_ERROR');
  if(p.hold)return await new Promise(resolve=>resolveFetch=()=>resolve(response));return response;}};
const fn=vm.runInNewContext('('+p.source+')',sandbox);
const cfg={nonce:'a'.repeat(32),session_id:'b'.repeat(32),shop_id:'shop-A',user_id:'operator-A',
 page_url:sandbox.location.href,document_epoch:'123',...(p.cfg||{})};
const set=(m,k,v)=>m[symbol].values_.get(k).value_.storedValue=v;
if(p.before==='operator')set(self,'id','other-operator');
if(p.before==='expired')set(self,'loginExpired',true);
(async()=>{
 const started=fn(cfg,'start');let duplicate=null;
 if(p.duplicate)duplicate=fn(cfg,'start');
 if(p.after==='operator')set(self,'id','other-operator');
 if(p.after==='root')sandbox.window.__monaGlobalStore.data.initContextData.Store.instance=model({selfInfo:self,shopInfo:shop});
 if(p.after==='epoch')sandbox.performance.timeOrigin=124;
 if(p.cancelBefore)fn(cfg,'cancel');
 if(resolveFetch)resolveFetch();
 await new Promise(resolve=>setImmediate(resolve));
 const read=fn(cfg,'read');const cancelled=fn(cfg,'cancel');
 const slot=Object.getOwnPropertyDescriptor(sandbox.window,Symbol.for('nativeReception.douyinShopLabel.v1'));
 console.log(JSON.stringify({started,duplicate,read,cancelled,calls,remaining:slot?slot.value.requests.size:0}));
})().catch(()=>process.exit(2));
"""


class DouyinShopLabelJavaScriptTests(unittest.TestCase):
    def run_case(self, **changes):
        result = subprocess.run(["node", "-e", HARNESS], input=json.dumps(
            {"source": SOURCE.read_text(encoding="utf-8"), **changes}, ensure_ascii=True),
            text=True, encoding="utf-8", capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_official_fields_require_same_current_mst_and_return_only_controlled_result(self):
        result = self.run_case()
        self.assertEqual(result["started"]["status"], "STARTED")
        self.assertEqual(result["read"]["status"], "READY")
        self.assertEqual(result["read"]["shop_name"], "官方衣服店")
        self.assertEqual(result["read"]["identity_source"], "douyin_currentuser_v1")
        self.assertEqual(result["read"]["user_id"], "operator-A")
        self.assertNotIn("data", result["read"])
        self.assertEqual(result["remaining"], 0)
        self.assertEqual(result["calls"], [{"url": "https://pigeon.jinritemai.com/backstage/currentuser",
            "method": "GET", "mode": "cors", "credentials": "include", "redirect": "error",
            "cache": "no-store", "headerKeys": []}])

    def test_one_nonce_never_starts_a_second_http_request(self):
        result = self.run_case(duplicate=True)
        self.assertEqual(len(result["calls"]), 1)
        self.assertEqual(result["duplicate"]["reason"], "DY_LABEL_ALREADY_STARTED")

    def test_cross_shop_or_operator_api_result_never_exports_name(self):
        for changes in ({"ShopId": "other-shop"}, {"ToutiaoId": "other-operator"}):
            with self.subTest(field=tuple(changes)):
                result = self.run_case(data=changes)
                self.assertEqual(result["read"]["reason"], "DY_LABEL_OFFICIAL_IDENTITY_MISMATCH")
                self.assertNotIn("shop_name", result["read"])

    def test_sub_toutiao_id_never_falls_back_for_the_current_official_operator_id(self):
        result = self.run_case(data={"ToutiaoId": "other-operator", "SubToutiaoId": "operator-A"})
        self.assertEqual(result["read"]["reason"], "DY_LABEL_OFFICIAL_IDENTITY_MISMATCH")
        self.assertNotIn("shop_name", result["read"])

    def test_official_code_must_be_numeric_zero(self):
        for code in (1, -1, "0", None, False, True):
            with self.subTest(code=code):
                result = self.run_case(body={"code": code})
                self.assertEqual(result["read"]["reason"], "DY_LABEL_RESPONSE_UNVERIFIED")
                self.assertNotIn("shop_name", result["read"])

    def test_invalid_official_name_and_getter_are_rejected(self):
        for name in (None, 1, "", "  ", "店" * 81, "name\n", "name\u202e"):
            with self.subTest(kind=type(name).__name__):
                result = self.run_case(data={"ShopName": name})
                self.assertEqual(result["read"]["reason"], "DY_LABEL_NAME_INVALID")
        self.assertEqual(self.run_case(nameGetter=True)["read"]["reason"], "DY_LABEL_NAME_INVALID")

    def test_bad_http_and_content_type_cannot_be_treated_as_identity(self):
        for changes in ({"response": {"status": 403, "ok": False}},
                        {"response": {"url": "https://other.example/currentuser"}},
                        {"contentType": "text/html"}):
            with self.subTest(changes=changes):
                result = self.run_case(**changes)
                self.assertEqual(result["read"]["reason"], "DY_LABEL_RESPONSE_UNVERIFIED")

    def test_normal_cors_failure_is_fixed_and_never_uses_an_alternate_sender_or_request(self):
        result = self.run_case(reject=True)
        self.assertEqual(result["read"]["reason"], "DY_LABEL_REQUEST_FAILED")
        self.assertEqual(len(result["calls"]), 1)
        self.assertNotIn("PRIVATE_COOKIE", json.dumps(result))

    def test_unverified_account_does_not_request(self):
        for before in ("operator", "expired"):
            with self.subTest(before=before):
                result = self.run_case(before=before)
                self.assertEqual(result["calls"], [])
                self.assertEqual(result["started"]["reason"], "DY_LABEL_ACCOUNT_UNVERIFIED")

    def test_changed_current_account_root_or_document_invalidates_the_old_result(self):
        for after in ("operator", "root", "epoch"):
            with self.subTest(after=after):
                result = self.run_case(after=after, hold=True)
                self.assertNotEqual(result["read"]["status"], "READY")
                self.assertNotIn("shop_name", result["read"])

    def test_cancelled_request_cannot_publish_late_success(self):
        result = self.run_case(hold=True, cancelBefore=True)
        self.assertEqual(result["read"]["reason"], "DY_LABEL_CONTEXT_CHANGED")
        self.assertNotIn("shop_name", result["read"])
        self.assertEqual(result["remaining"], 0)

    def test_wrong_expected_id_and_bad_nonce_make_no_request(self):
        for cfg in ({"shop_id": "other-shop"}, {"user_id": "other-user"},
                    {"nonce": "bad"}, {"session_id": "bad"},
                    {"page_url": "https://im.jinritemai.com/another"}):
            with self.subTest(field=tuple(cfg)):
                self.assertEqual(self.run_case(cfg=cfg)["calls"], [])


if __name__ == "__main__":
    unittest.main()
