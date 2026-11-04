"""The probe's structure redaction runs on synthetic values, without Qt pages."""
import json
import shutil
import subprocess
import unittest
from scripts.inspect_reception_schema import SCHEMA_SCRIPT, frame_reference


class SchemaFrameTests(unittest.TestCase):
    def test_exact_official_host_only_and_no_parameters(self):
        result = frame_reference("https://im.jinritemai.com/pc_seller_v2/main/workspace?secret=PRIVATE#PRIVATE")
        self.assertTrue(result["allowed"])
        self.assertEqual(result["path"], "/pc_seller_v2/main/workspace")
        for url in ("https://im.jinritemai.com.evil.example/", "http://im.jinritemai.com/", "https://im.jinritemai.com:444/"):
            self.assertFalse(frame_reference(url)["allowed"])

    def test_identity_like_path_segments_are_redacted(self):
        self.assertNotIn("123456789", frame_reference("https://mms.pinduoduo.com/chat/123456789")["path"])

    @unittest.skipUnless(shutil.which("node"), "Node needed for synthetic redaction verification")
    def test_structure_never_serializes_values_or_dynamic_identity_keys(self):
        harness = r"""
const node={tagName:'TEXTAREA',id:'chat-input',className:'message-input',disabled:false,parentElement:null,children:[],textContent:'',
 attributes:[{name:'data-user-id',value:'REAL_PRIVATE_ID'}],
 getClientRects:()=>[{}],getAttribute:key=>key==='role'?'textbox':null,
 __reactProps$fixture:{customerId:'REAL_PRIVATE_ID',content:'PRIVATE_CUSTOMER_TEXT',
   conversationMap:{'123456789':{messageId:'REAL_MESSAGE_ID'},AliceNickname:{text:'PRIVATE_MESSAGE'}}}};
global.getComputedStyle=()=>({display:'block',visibility:'visible'});
global.document={querySelectorAll:selector=>selector==='*'?[node]:selector.startsWith('input,')?[node]:[]};
global.window={__INITIAL_STATE__:{conversationMap:{'123456789':{customerId:'REAL_PRIVATE_ID'},AliceNickname:{text:'PRIVATE_MESSAGE'}}}};
process.stdout.write(JSON.stringify(eval(SCRIPT)));
""".replace("SCRIPT", json.dumps(SCHEMA_SCRIPT))
        proc = subprocess.run([shutil.which("node"), "-e", harness], text=True, encoding="utf-8", capture_output=True, timeout=10, check=True)
        result = json.loads(proc.stdout)
        self.assertTrue(result["values_redacted"])
        self.assertEqual(result["controls"][0]["data_attributes"][0]["value"]["type"], "string")
        for private in ("REAL_PRIVATE_ID", "PRIVATE_CUSTOMER_TEXT", "REAL_MESSAGE_ID", "PRIVATE_MESSAGE", "123456789", "AliceNickname"):
            self.assertNotIn(private, proc.stdout)


if __name__ == "__main__":
    unittest.main()
