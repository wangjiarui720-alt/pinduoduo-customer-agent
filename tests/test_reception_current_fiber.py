"""Committed-root regressions using synthetic DOM/Fiber/MST, no real platform."""
import copy
import json
import shutil
import subprocess
import unittest

from core.reception_dom import (DEFAULT_PROFILES, build_account_identity_script,
    build_snapshot_script, normalize_snapshot)
from tests.test_reception_dom import HARNESS


# This fixture is self-contained; no test or production source imports temp files.
CURRENT_TREE = r"""
const list=document.querySelectorAll('.messageList')[0],bubbles=list.querySelectorAll('.leaveMessage');
const original=list.__reactFiber$fixture.return.memoizedProps.data;
const scalar=(m,k)=>m[Object.getOwnPropertySymbols(m)[0]].values_.get(k).value_.storedValue;
const duplicate={},map=new Map();
for(const k of ['serverId','conversationId','sender','content']){
 Object.defineProperty(duplicate,k,{get(){throw Error('application getter must not run');}});
 map.set(k,{value_:{storedValue:scalar(original[0],k)}});
}duplicate[Symbol('mobx administration')]={values_:map};
const staleData=[duplicate,...original.slice(1)],rootState={};
const ra={tag:3,stateNode:rootState,return:null},rb={tag:3,stateNode:rootState,return:null};
ra.alternate=rb;rb.alternate=ra;rootState.current=rb;
const pa={tag:0,return:ra,memoizedProps:{data:p.kind==='stale_list'||p.kind==='shared_child'?staleData:original}},
      pb={tag:0,return:rb,memoizedProps:{data:original}};
pa.alternate=pb;pb.alternate=pa;ra.child=pa;rb.child=pb;
const la={tag:5,stateNode:list,return:pa},lb={tag:5,stateNode:list,return:pb};
la.alternate=lb;lb.alternate=la;pa.child=la;pb.child=lb;list.__reactFiber$fixture=la;
let previousA=null,previousB=null;
for(let index=0;index<bubbles.length;index++){
 const bubble=bubbles[index];
 const oldModel=index===0&&['stale_bubble','committed_clone'].includes(p.kind)?duplicate:original[index];
 const currentModel=index===0&&p.kind==='committed_clone'?duplicate:original[index];
 const a={tag:0,return:la,memoizedProps:{message:oldModel}},b={tag:0,return:lb,memoizedProps:{message:currentModel}};
 a.alternate=b;b.alternate=a;
 const ah={tag:5,stateNode:bubble,return:a},bh={tag:5,stateNode:bubble,return:b};
 ah.alternate=bh;bh.alternate=ah;a.child=ah;b.child=bh;bubble.__reactFiber$fixture=ah;
 if(previousA)previousA.sibling=a;else la.child=a;
 if(previousB)previousB.sibling=b;else lb.child=b;
 previousA=a;previousB=b;
}
if(p.kind==='shared_child'){pb.child=la;la.alternate=null;}
if(p.kind==='missing_current')delete rootState.current;
if(p.kind==='accessor_current')Object.defineProperty(rootState,'current',{get(){throw Error('root getter must not run');}});
if(p.kind==='multiple_roots'){
 const foreignState={},fr={tag:3,stateNode:foreignState,return:null};foreignState.current=fr;
 bubbles[0].__reactFiber$fixture.return.return=fr;
}
if(p.kind==='tree_budget'){
 let n=pb;for(let i=0;i<40001;i++){const child={tag:0,return:rb};n.sibling=child;n=child;}
}
if(p.kind==='tree_cycle')pb.sibling=pb;
if(p.kind==='anchor_cycle'){
 ra.return=ra;rb.return=rb;
}
if(p.kind==='custom_iterator')Object.defineProperty(original,Symbol.iterator,{get(){throw Error('array iterator must not run');}});
if(p.kind==='indexed_accessor')Object.defineProperty(original,'0',{get(){throw Error('array getter must not run');}});
"""


@unittest.skipUnless(shutil.which("node"), "Node required for committed-root contract")
class CurrentFiberReaderTests(unittest.TestCase):
    def read(self, kind="normal", extra="", *, account_only=False, readonly=False, expected_draft=""):
        profile = copy.deepcopy(DEFAULT_PROFILES["douyin"])
        if not readonly:
            profile.update(read_only=False, allow_send=True, send_protocol="two_phase_react",
                revision="synthetic-current-root-v1", evidence="Synthetic only; never a production page")
        builder = build_account_identity_script if account_only else build_snapshot_script
        script = "(()=>{" + CURRENT_TREE + extra + "return " + builder("douyin", profile) + ";})()"
        proc = subprocess.run([shutil.which("node"), "-e", HARNESS], input=json.dumps({
            "script": script, "kind": kind, "nativeFixture": True, "nativeSendFixture": True}),
            capture_output=True, text=True, encoding="utf-8", check=True, timeout=12)
        value = json.loads(proc.stdout)
        self.assertEqual(value["clicks"], 0)
        self.assertEqual(value["composer"], expected_draft)
        self.assertEqual(value["nativeSent"], [])
        return value["result"]

    def test_current_alternate_reads_complete_models_and_native_identity(self):
        raw = self.read()
        self.assertTrue(raw["replyable"], raw["diagnostics"])
        self.assertEqual([m["message_id"] for m in raw["messages"]],
                         ["server-actual-1", "server-actual-2", "server-actual-3"])
        self.assertEqual(raw["identity"]["operator_id"], "operator-actual-1")

    def test_stale_list_and_bubble_use_only_root_current_forward_members(self):
        for kind in ("stale_list", "stale_bubble"):
            with self.subTest(kind=kind):
                raw = self.read(kind)
                self.assertFalse(raw["render_pending"])
                self.assertTrue(raw["replyable"], raw["diagnostics"])
                self.assertEqual([m["message_id"] for m in raw["messages"]],
                                 ["server-actual-1", "server-actual-2", "server-actual-3"])

    def test_shared_child_uses_forward_parent_even_if_return_points_to_old_parent(self):
        raw = self.read("shared_child")
        self.assertFalse(raw["render_pending"])
        self.assertTrue(raw["replyable"], raw["diagnostics"])
        self.assertEqual(len(raw["messages"]), 3)

    def test_same_id_committed_clone_remains_unaccepted_and_cannot_be_forced_replyable(self):
        raw = self.read("committed_clone")
        self.assertTrue(raw["render_pending"])
        self.assertIn("NATIVE_RENDER_PENDING", raw["eligibility_diagnostics"])
        self.assertFalse(raw["at_latest"])
        self.assertFalse(raw["replyable"])
        self.assertNotIn("server-actual-1", [m["message_id"] for m in raw["messages"]])
        raw["replyable"] = True
        self.assertFalse(normalize_snapshot(raw, "douyin")["replyable"])

    def test_missing_accessor_or_multiple_roots_are_fatal_without_old_branch_fallback(self):
        for kind in ("missing_current", "accessor_current", "multiple_roots", "tree_cycle", "anchor_cycle"):
            with self.subTest(kind=kind):
                raw = self.read(kind)
                self.assertIn("NATIVE_FIBER_CURRENT_UNVERIFIED", raw["diagnostics"])
                self.assertEqual(raw["messages"], [])
                self.assertFalse(raw["at_latest"])
                self.assertFalse(raw["replyable"])

    def test_incomplete_current_tree_budget_never_admits_a_partial_frame(self):
        raw = self.read("tree_budget")
        self.assertIn("NATIVE_FIBER_CURRENT_BUDGET_EXHAUSTED", raw["diagnostics"])
        self.assertEqual(raw["messages"], [])
        self.assertEqual(raw["baseline"], {})
        self.assertFalse(raw["replyable"])

    def test_root_change_after_model_read_blocks_before_final_baseline(self):
        raw = self.read(extra="const computed=getComputedStyle;global.getComputedStyle=node=>{"
            "if(node===button)rootState.current=ra;return computed(node);};")
        self.assertIn("NATIVE_FIBER_CURRENT_CHANGED", raw["diagnostics"])
        self.assertEqual(raw["baseline"], {})
        self.assertFalse(raw["at_latest"])
        self.assertFalse(raw["replyable"])

    def test_account_identity_mode_is_independent_of_fiber_current_proof(self):
        raw = self.read("missing_current", account_only=True, readonly=True)
        self.assertTrue(raw["account_identity_verified"])
        self.assertEqual(raw["account_diagnostics"], [])
        self.assertNotIn("NATIVE_FIBER_CURRENT_UNVERIFIED", raw["diagnostics"])

    def test_default_readonly_cannot_be_upgraded_by_current_fiber_membership(self):
        raw = self.read(readonly=True)
        self.assertTrue(raw["account_identity_verified"])
        self.assertIn("READ_ONLY_NATIVE_ADAPTER", raw["diagnostics"])
        self.assertFalse(raw["replyable"])

    def test_custom_array_iterator_is_ignored_and_index_getter_is_not_called(self):
        self.assertTrue(self.read("custom_iterator")["replyable"])
        raw = self.read("indexed_accessor")
        self.assertIn("NATIVE_MESSAGE_MODELS_UNAVAILABLE", raw["diagnostics"])
        self.assertFalse(raw["replyable"])

    def test_bottom_account_draft_attachment_and_tail_guards_are_preserved(self):
        mutations = (
            "document.querySelectorAll('.messageList')[0].children['.scroller'][0].scrollTop=200;",
            "window.__monaGlobalStore.data.initContextData.Store.instance[Object.getOwnPropertySymbols(window.__monaGlobalStore.data.initContextData.Store.instance)[0]].values_.delete('shopInfo');",
            "composer.value='Human own draft';",
            "document.querySelectorAll('#im-input-box')[0].children['img,video,audio,canvas']=[new Element('IMG')];",
            "document.querySelectorAll('.messageList')[0].children['.leaveMessage'].pop();",
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                expected = "Human own draft" if "Human own draft" in mutation else ""
                self.assertFalse(self.read(extra=mutation, expected_draft=expected)["replyable"])


if __name__ == "__main__":
    unittest.main()
