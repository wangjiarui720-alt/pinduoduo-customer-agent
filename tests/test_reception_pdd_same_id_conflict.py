"""Synthetic PDD same-ID model disagreements; no platform or real customer access."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from core.reception_dom import build_snapshot_script, normalize_snapshot
from tests import test_reception_pinduoduo_send_closure as reader_harness
from tests.test_reception_pinduoduo_send_attempt import HARNESS as SENDER_HARNESS


def buyer(message_id, text, role="user"):
    return {"msg_id": str(message_id), "type": 0,
            "from": {"uid": "conv", "role": role},
            "to": {"uid": "shop-actual-1", "role": "mall_cs"}, "content": text}


@unittest.skipUnless(shutil.which("node"), "Node required for the synthetic DOM")
class PddSameIdConflictTests(unittest.TestCase):
    def read(self, rows, last):
        harness = reader_harness.PddReaderHarnessTests("test_loaded_native_ids_are_scoped_and_trigger_remains_last")
        out = harness.run_harness(build_snapshot_script("pinduoduo"), rows, last)
        self.assertEqual(out["clicks"], 0)
        return normalize_snapshot(out["result"], "pinduoduo")

    def test_same_scoped_buyer_id_with_different_explicit_text_blocks(self):
        data = self.read([buyer(101, "different")], buyer(101, "expected"))
        self.assertFalse(data["replyable"])
        self.assertIn("CONVERSATION_MODEL_BASELINE_UNVERIFIED", data["diagnostics"])

    def test_same_scoped_id_with_explicit_seller_text_blocks(self):
        seller = {"msg_id": "101", "type": 0,
                  "from": {"uid": "shop-actual-1", "mall_id": "shop-actual-1", "role": "mall_cs"},
                  "to": {"uid": "conv", "role": "user"}, "content": "expected"}
        data = self.read([seller], buyer(101, "expected"))
        self.assertFalse(data["replyable"])
        self.assertIn("CONVERSATION_MODEL_BASELINE_UNVERIFIED", data["diagnostics"])

    def test_duplicate_id_with_conflicting_body_is_order_independent(self):
        for rows in ([buyer(101, "expected"), buyer(101, "other")],
                     [buyer(101, "other"), buyer(101, "expected")]):
            with self.subTest(rows=rows):
                self.assertFalse(self.read(rows, buyer(101, "expected"))["replyable"])

    def test_equal_or_absent_body_keeps_existing_behavior(self):
        for rows in ([buyer(101, "expected")], [buyer(101, "expected"), buyer(101, "expected")],
                     [{"msg_id": "101", "from": {"uid": "conv"}}], []):
            with self.subTest(rows=rows):
                self.assertTrue(self.read(rows, buyer(101, "expected"))["replyable"])

    def test_unknown_role_card_scope_or_nonstring_is_not_called_text_conflict(self):
        unknown = buyer(101, "different", "unknown")
        card = buyer(101, "different"); card["type"] = 99
        scopeless = buyer(101, "different"); scopeless.pop("to")
        nonstring = buyer(101, "different"); nonstring["content"] = {"value": "different"}
        for row in (unknown, card, scopeless, nonstring):
            with self.subTest(row=row):
                self.assertTrue(self.read([row], buyer(101, "expected"))["replyable"])

    def test_different_unproven_id_remains_unresolved(self):
        data = self.read([buyer(101, "expected"), buyer(102, "later")], buyer(101, "expected"))
        self.assertTrue(data["replyable"])

    def test_real_sender_blocks_conflict_before_native_input(self):
        source = (Path(__file__).resolve().parents[1] / "core/reception_pinduoduo_snapshot.js").read_text(encoding="utf8")
        marker = "const app={__vue__:{$store:{state:{chatList}}}};"
        self.assertEqual(SENDER_HARNESS.count(marker), 1)
        harness = SENDER_HARNESS.replace(marker,
            "chatList[0].messageList=[{msg_id:'m1',type:0,from:{uid:'conv',role:'user'},"
            "to:{uid:'shop-actual-1',role:'mall_cs'},content:'different'}];\n" + marker)
        proc = subprocess.run([shutil.which("node"), "-e", harness],
                              input=json.dumps(dict(scenario="normal", source=source, generated=None)),
                              text=True, encoding="utf8", capture_output=True, check=True, timeout=10)
        out = json.loads(proc.stdout)
        self.assertFalse(out["before"]["replyable"])
        self.assertEqual(out["first"]["status"], "BLOCKED")
        self.assertEqual(out["clicks"], 0)
        self.assertEqual(out["inputs"], 0)


if __name__ == "__main__":
    unittest.main()
