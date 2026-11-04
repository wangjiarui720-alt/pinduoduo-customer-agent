"""Actual bridge-builder AST + Node; no Qt/browser/profile or model construction."""
import ast
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from tests.test_reception_douyin_cache_reader import HARNESS as CACHE_HARNESS, SOURCE as CACHE_SOURCE


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = {"schema_version": 1, "platform": "douyin", "account_identity_verified": True,
    "account_diagnostics": [], "identity": {"shop_id": "BOUND_SHOP", "operator_id": "BOUND_OPERATOR"}}


def load_actual_builder(name="build_cache_snapshot_script"):
    """Compile the persisted function unchanged, excluding unrelated QObject imports."""
    tree = ast.parse((ROOT / "ui/reception_cache_observer.py").read_text(encoding="utf-8"))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                    and node.name == name)
    constants = next(node for node in tree.body if isinstance(node, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == "DIAGNOSTICS" for target in node.targets))
    namespace = {"json": json, "Path": Path, "__file__": str(ROOT / "ui/reception_cache_observer.py")}
    exec(compile(ast.Module(body=[constants, function], type_ignores=[]), str(ROOT / "ui/reception_cache_observer.py"), "exec"), namespace)
    return namespace[name]


BRIDGE_SETUP = r"""
let readerCalls=0,accountReads=0;
globalThis.testAccount=()=>{
 const value=p.accounts[Math.min(accountReads,p.accounts.length-1)];accountReads++;
 if(value==='throw')throw Error('SECRET_ACCOUNT_EXCEPTION_BODY');
 return value;
};
let result,escaped=false;
try{result=eval(source);}catch(_){escaped=true;result=null;}
"""
HARNESS = CACHE_HARNESS.replace("const result=eval(source)();", BRIDGE_SETUP).replace(
    "{result,getterCalls,appCalls,domCalls,networkCalls,sdkCalls,sourceCalls}",
    "{result,escaped,readerCalls,accountReads,getterCalls,appCalls,domCalls,networkCalls,sdkCalls,sourceCalls}")


def frame(groups=None, **changes):
    value = {"schema_version": 1, "platform": "douyin", "source": "loaded_cache_current_model", "readonly": True,
        "status": "CACHE_READ", "cache_initialization_ready": True, "total_groups": 1,
        "groups": groups if groups is not None else [{"conversation_id": "SYNTHETIC_CONVERSATION",
            "total_messages": 1, "messages": [{"observed_server_id": "SYNTHETIC_SERVER_ID",
                "conversation_id": "SYNTHETIC_CONVERSATION"}], "truncated": False}],
        "truncated": False, "diagnostics": []}
    value.update(changes)
    return value


TOKEN_A, TOKEN_B = "a" * 32, "b" * 32
SCAN_KEYS = {"schema_version", "persistent", "pass_index", "batch_index", "groups_target", "groups_started",
             "groups_finished", "messages_examined", "pending_groups", "finished", "reset"}


def cursor_frame(**changes):
    return frame(schema_version=2, scan={"schema_version": 1, "persistent": True, "pass_index": 1,
        "batch_index": 1, "groups_target": 1, "groups_started": 1, "groups_finished": 1,
        "messages_examined": 1, "pending_groups": 0, "finished": True, "reset": True}, **changes)


@unittest.skipUnless(shutil.which("node"), "Node required for isolated renderer bridge fixtures")
class ReceptionCacheBridgeTests(unittest.TestCase):
    def execute(self, *, accounts=None, fake=None, reader_expression=None, case="ready", observer_token=None):
        if reader_expression is None:
            body = "return " + json.dumps(fake) + ";" if fake is not None else "return (" + CACHE_SOURCE + ")(options);"
            reader_expression = "(function(options){readerCalls++;" + body + "})"
        builder = load_actual_builder()
        script = builder("BOUND_SHOP", "BOUND_OPERATOR", observer_token=observer_token,
                         reader_source=reader_expression, account_script="testAccount()")
        process = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": script, "case": case, "accounts": accounts or [ACCOUNT, ACCOUNT]}),
            capture_output=True, text=True, encoding="utf-8", timeout=10, check=True)
        output = json.loads(process.stdout)
        self.assertFalse(output["escaped"], "bridge must contain exceptions before page-console/IPC boundaries")
        self.assertEqual([output[name] for name in ("getterCalls", "appCalls", "domCalls", "networkCalls", "sdkCalls", "sourceCalls")], [0]*6)
        self.assertNotIn("SECRET_", process.stdout)
        self.assertNotIn("LOCAL_ONLY", process.stdout)
        self.assertNotIn("INITIAL_ONLY", process.stdout)
        return output

    def sequence(self, steps, *, case="limits"):
        builder = load_actual_builder()
        cleanup = load_actual_builder("build_cache_cleanup_script")
        scripts = [cleanup(token, reader_source=CACHE_SOURCE) if action == "cleanup" else
                   builder("BOUND_SHOP", "BOUND_OPERATOR", observer_token=token,
                           reader_source=CACHE_SOURCE, account_script="testAccount()")
                   for action, token in steps]
        harness = HARNESS.replace("try{result=eval(source);}catch(_){escaped=true;result=null;}",
            "try{result=[];for(const script of p.scripts)result.push(eval(script));}catch(_){escaped=true;result=null;}")
        process = subprocess.run([shutil.which("node"), "-e", harness],
            input=json.dumps({"source": scripts[0], "scripts": scripts, "case": case, "accounts": [ACCOUNT, ACCOUNT]}),
            capture_output=True, text=True, encoding="utf-8", timeout=15, check=True)
        output = json.loads(process.stdout)
        self.assertFalse(output["escaped"])
        self.assertEqual([output[key] for key in ("getterCalls", "appCalls", "domCalls", "networkCalls", "sdkCalls", "sourceCalls")], [0]*6)
        for forbidden in ("SECRET_", "LOCAL_ONLY", "INITIAL_ONLY", "BOUND_", TOKEN_A, TOKEN_B):
            self.assertNotIn(forbidden, process.stdout)
        return output["result"]

    def assert_rejected(self, result, code="CACHE_ACCOUNT_UNVERIFIED"):
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertEqual(result["groups"], [])
        self.assertFalse(result["account_identity_verified"])
        self.assertFalse(result["binding_matches"])
        self.assertIn(code, result["diagnostics"])
        self.assertNotIn("BOUND_", json.dumps(result))

    def test_real_reader_and_exact_pre_post_binding_project_only_current_ids(self):
        output = self.execute()
        result = output["result"]
        self.assertEqual((output["accountReads"], output["readerCalls"]), (2, 1))
        self.assertTrue(result["account_identity_verified"])
        self.assertTrue(result["binding_matches"])
        self.assertEqual(result["status"], "CACHE_READ")
        self.assertEqual(len(result["groups"]), 2)
        self.assertEqual(result["groups"][0]["messages"][0],
            {"observed_server_id": "OBSERVED_SERVER_0_0", "conversation_id": "OBSERVED_CONVERSATION_0"})
        self.assertNotIn("BOUND_", json.dumps(result))

    def test_pre_account_failure_or_wrong_exact_binding_prevents_any_cache_read(self):
        variants = [dict(ACCOUNT, account_identity_verified=False), dict(ACCOUNT, account_identity_verified=1),
            dict(ACCOUNT, schema_version=2), dict(ACCOUNT, platform="pinduoduo"),
            dict(ACCOUNT, account_diagnostics=["SECRET_ACCOUNT_DIAGNOSTIC"]),
            dict(ACCOUNT, identity={"shop_id": "OTHER_SHOP", "operator_id": "BOUND_OPERATOR"}),
            dict(ACCOUNT, identity={"shop_id": "BOUND_SHOP", "operator_id": "OTHER_OPERATOR"})]
        for account in variants:
            with self.subTest(account=account):
                output = self.execute(accounts=[account, ACCOUNT])
                self.assertEqual((output["accountReads"], output["readerCalls"]), (1, 0))
                self.assert_rejected(output["result"])

    def test_post_account_failure_or_wrong_binding_discards_the_whole_read_payload(self):
        variants = [dict(ACCOUNT, account_identity_verified=False),
            dict(ACCOUNT, account_diagnostics=["SECRET_POST_DIAGNOSTIC"]),
            dict(ACCOUNT, identity={"shop_id": "OTHER_SHOP", "operator_id": "BOUND_OPERATOR"}),
            dict(ACCOUNT, identity={"shop_id": "BOUND_SHOP", "operator_id": "OTHER_OPERATOR"})]
        for account in variants:
            with self.subTest(account=account):
                output = self.execute(accounts=[ACCOUNT, account])
                self.assertEqual((output["accountReads"], output["readerCalls"]), (2, 1))
                self.assert_rejected(output["result"])
                self.assertNotIn("OBSERVED_SERVER", json.dumps(output["result"]))

    def test_renderer_fixed_whitelist_removes_raw_body_identity_and_unknown_diagnostic_values(self):
        raw = frame(content="SECRET_TOP_BODY", token="SECRET_TOKEN", raw_id="SECRET_ID",
            diagnostics=["SECRET_UNKNOWN_DIAGNOSTIC", "CACHE_FIELD_UNVERIFIED"])
        raw["groups"][0].update(shop_id="SECRET_SHOP", text="SECRET_GROUP_BODY")
        raw["groups"][0]["messages"][0].update(text="SECRET_MESSAGE_BODY", id="SECRET_CLIENT_ID", ext={"token":"SECRET_TOKEN"})
        result = self.execute(fake=raw)["result"]
        self.assertEqual(set(result), {"schema_version", "platform", "source", "readonly", "status",
            "cache_initialization_ready", "total_groups", "groups", "truncated", "diagnostics",
            "account_identity_verified", "binding_matches"})
        self.assertEqual(set(result["groups"][0]), {"conversation_id", "total_messages", "messages", "truncated"})
        self.assertEqual(set(result["groups"][0]["messages"][0]), {"observed_server_id", "conversation_id"})
        self.assertEqual(result["diagnostics"], ["CACHE_FIELD_UNVERIFIED", "CACHE_FIELD_UNVERIFIED"])

    def test_projection_does_not_invoke_extra_or_named_field_application_getters(self):
        raw = json.dumps(frame())
        reader = "(function(){readerCalls++;const r=" + raw + ";" + \
            "Object.defineProperty(r,'content',{get:forbidden});" + \
            "Object.defineProperty(r.groups[0].messages[0],'observed_server_id',{get:forbidden});return r;})"
        result = self.execute(reader_expression=reader)["result"]
        self.assertIsNone(result["groups"][0]["messages"][0]["observed_server_id"])

    def test_reader_and_account_exceptions_return_only_a_fixed_failure_frame(self):
        for options in ({"reader_expression":"(function(){readerCalls++;throw Error('SECRET_READER_EXCEPTION_BODY');})"},
                        {"accounts":["throw", ACCOUNT]}, {"accounts":[ACCOUNT, "throw"]}):
            with self.subTest(options=options):
                result = self.execute(**options)["result"]
                self.assertEqual(result["status"], "UNVERIFIED")
                self.assertEqual(result["groups"], [])
                self.assertIn("CACHE_READ_FAILED", result["diagnostics"])

    def test_more_than_32_groups_cannot_be_silently_projected_as_complete(self):
        group = frame()["groups"][0]
        raw = frame(groups=[dict(group, conversation_id="SYNTHETIC_CONVERSATION_"+str(i)) for i in range(33)], total_groups=33)
        result = self.execute(fake=raw)["result"]
        self.assertEqual(len(result["groups"]), 32)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["status"], "CACHE_PARTIAL")
        self.assertIn("CACHE_SAMPLE_TRUNCATED", result["diagnostics"])

    def test_more_than_32_messages_marks_both_group_and_frame_incomplete(self):
        raw = frame()
        raw["groups"][0]["messages"] *= 33
        raw["groups"][0]["total_messages"] = 33
        result = self.execute(fake=raw)["result"]
        self.assertEqual(len(result["groups"][0]["messages"]), 32)
        self.assertTrue(result["groups"][0]["truncated"])
        self.assertTrue(result["truncated"])
        self.assertEqual(result["status"], "CACHE_PARTIAL")
        self.assertIn("CACHE_SAMPLE_TRUNCATED", result["diagnostics"])

    def test_excess_diagnostics_are_bounded_but_cannot_hide_truncation(self):
        result = self.execute(fake=frame(diagnostics=["CACHE_FIELD_UNVERIFIED"]*17))["result"]
        self.assertEqual(len(result["diagnostics"]), 16)
        self.assertIn("CACHE_SAMPLE_TRUNCATED", result["diagnostics"])
        self.assertTrue(result["truncated"])
        self.assertEqual(result["status"], "CACHE_PARTIAL")

    def test_v2_scan_uses_fixed_bounded_metadata_without_tokens_or_private_fields(self):
        raw = cursor_frame()
        raw["scan"].update(private_id="SECRET_SCAN_ID", text="SECRET_SCAN_BODY", observer_token="SECRET_TOKEN",
                           pass_index=True, messages_examined=1000000000001)
        result = self.execute(fake=raw, observer_token=TOKEN_A)["result"]
        self.assertEqual(result["schema_version"], 2)
        self.assertEqual(set(result["scan"]), SCAN_KEYS)
        self.assertIsNone(result["scan"]["pass_index"])
        self.assertIsNone(result["scan"]["messages_examined"])
        self.assertTrue(result["scan"]["persistent"])

    def test_v2_named_scan_accessor_is_not_called(self):
        raw = json.dumps(cursor_frame())
        reader = "(function(){readerCalls++;const r=" + raw + ";" + \
            "Object.defineProperty(r.scan,'pass_index',{get:forbidden});return r;})"
        result = self.execute(reader_expression=reader, observer_token=TOKEN_A)["result"]
        self.assertIsNone(result["scan"]["pass_index"])
        self.assertEqual(set(result["scan"]), SCAN_KEYS)

    def test_v2_account_failure_discards_scan_as_well_as_all_ids(self):
        invalid = dict(ACCOUNT, account_identity_verified=False)
        for accounts in ([invalid, ACCOUNT], [ACCOUNT, invalid]):
            with self.subTest(pre_failure=accounts[0] is invalid):
                result = self.execute(fake=cursor_frame(), observer_token=TOKEN_A, accounts=accounts)["result"]
                self.assertEqual(result["schema_version"], 2)
                self.assert_rejected(result)
                self.assertNotIn("scan", result)
                self.assertNotIn("SYNTHETIC_SERVER", json.dumps(result))

    def test_invalid_tokens_are_rejected_before_reader_or_cleanup_build(self):
        builder, cleanup = load_actual_builder(), load_actual_builder("build_cache_cleanup_script")
        for token in ("", "a" * 31, "a" * 33, "A" * 32, "g" * 32, True, 1, "a" * 31 + "\n"):
            with self.subTest(token=token):
                with self.assertRaisesRegex(ValueError, "cache_observer_token_invalid"):
                    builder("BOUND_SHOP", "BOUND_OPERATOR", observer_token=token,
                            reader_source="NEVER_EVALUATED", account_script="NEVER_EVALUATED")
                with self.assertRaisesRegex(ValueError, "cache_observer_token_invalid"):
                    cleanup(token, reader_source="NEVER_EVALUATED")

    def test_actual_v2_multiple_polls_reach_beyond_32_groups_and_messages(self):
        snapshots = self.sequence([("read", TOKEN_A)] * 24)
        finished = next((index for index, item in enumerate(snapshots)
                         if item.get("scan", {}).get("finished") is True), None)
        self.assertIsNotNone(finished, "finite synthetic map must complete a local traversal")
        first_pass = snapshots[:finished + 1]
        observed = {message["observed_server_id"] for item in first_pass
                    for group in item["groups"] for message in group["messages"]}
        self.assertEqual(len(observed), 33 * 33)
        self.assertIn("OBSERVED_SERVER_32_32", observed)
        self.assertGreater(finished, 0)
        self.assertTrue(first_pass[0]["scan"]["reset"])
        self.assertTrue(all(item["schema_version"] == 2 for item in first_pass))
        self.assertTrue(all(item["scan"]["reset"] is False for item in first_pass[1:]))
        self.assertEqual([item["scan"]["batch_index"] for item in first_pass], list(range(1, len(first_pass) + 1)))
        self.assertTrue(all(len(item["groups"]) <= 32 and all(len(group["messages"]) <= 32 for group in item["groups"])
                            for item in first_pass))

    def test_exact_cleanup_and_late_old_token_do_not_reset_new_cursor(self):
        result = self.sequence([("read", TOKEN_A), ("cleanup", TOKEN_A), ("read", TOKEN_B),
                                ("cleanup", TOKEN_A), ("read", TOKEN_A), ("read", TOKEN_B)])
        self.assertTrue(result[1]["cleanup_owned"])
        self.assertFalse(result[3]["cleanup_owned"])
        self.assertEqual(result[4]["status"], "UNVERIFIED")
        self.assertEqual(result[4]["groups"], [])
        self.assertTrue(result[2]["scan"]["reset"])
        self.assertFalse(result[5]["scan"]["reset"])
        self.assertEqual(result[5]["scan"]["batch_index"], result[2]["scan"]["batch_index"] + 1)


if __name__ == "__main__":
    unittest.main()
