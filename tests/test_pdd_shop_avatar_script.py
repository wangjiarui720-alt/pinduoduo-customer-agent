"""Exercise the read-only page script with a synthetic fetch implementation."""
import json
import shutil
import subprocess
import unittest
from ui.pdd_shop_avatar_script import SOURCE


NODE = shutil.which("node")
@unittest.skipUnless(NODE, "Node is needed for the isolated JavaScript runtime check")
class PddAvatarScriptTests(unittest.TestCase):
    def test_endpoints_identity_and_empty_logo(self):
        program = r'''
const fn = eval('(' + JSON.parse(process.argv[1]) + ')');
const mode = process.argv[2];
global.window = globalThis;
global.location = {protocol: 'https:', hostname: 'mms.pinduoduo.com', port: '',
 pathname: '/chat-merchant/index.html', href: 'https://mms.pinduoduo.com/chat-merchant/index.html'};
const cfg = {nonce:'a'.repeat(32), session_id:'b'.repeat(32), shop_id:'202', user_id:'101',
 page_url: location.href, document_epoch:''};
let calls=[];
global.fetch = async (url, options) => {
 calls.push({url, method:options.method, body:options.body, credentials:options.credentials, redirect:options.redirect});
 let result = calls.length === 1 ? {id: mode === 'user-mismatch' ? '999' : '101', mall_id:'202'} :
   {mallId: mode === 'shop-mismatch' ? '999' : '202', mallLogo: mode === 'empty' ? '' : 'https://cdn.pddpic.com/logo.png'};
 let bytes = new TextEncoder().encode(JSON.stringify({success:true,result})), consumed=false;
 return {ok:true,status:200,url,body:{getReader:()=>({read:async()=>{if(consumed)return {done:true};consumed=true;return {done:false,value:bytes}},cancel:async()=>{}})}};
};
const start = fn(cfg, 'start');
setTimeout(() => {cfg.document_epoch=start.document_epoch; const result=fn(cfg,'read');
 console.log(JSON.stringify({start,result,calls})); fn(cfg,'cancel');}, 20);
'''
        for mode in ("ok", "user-mismatch", "shop-mismatch", "empty"):
            with self.subTest(mode=mode):
                result = subprocess.run([NODE, "-e", program, json.dumps(SOURCE), mode],
                    capture_output=True, text=True, encoding="utf-8", timeout=5, check=True)
                data = json.loads(result.stdout)
                self.assertEqual(data["start"]["status"], "STARTED")
                self.assertEqual(data["result"]["status"], "READY" if mode == "ok" else "BLOCKED")
                self.assertEqual(len(data["calls"]), 1 if mode == "user-mismatch" else 2)
                self.assertTrue(all(c["method"] == "POST" and c["credentials"] == "same-origin"
                                    and c["redirect"] == "error" for c in data["calls"]))
                self.assertEqual(data["calls"][0]["body"], "")
                if len(data["calls"]) > 1: self.assertEqual(data["calls"][1]["body"], "{}")
                if mode == "ok": self.assertEqual(data["result"]["logo_url"], "https://cdn.pddpic.com/logo.png")
                else: self.assertNotIn("logo_url", data["result"])


if __name__ == "__main__": unittest.main()
