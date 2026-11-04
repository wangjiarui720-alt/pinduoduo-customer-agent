"""Duplicate loaded PDD message IDs, exercised with synthetic pages only."""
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


def seller(message_id, text):
    return {"msg_id": str(message_id), "type": 0,
            "from": {"uid": "shop-actual-1", "mall_id": "shop-actual-1", "role": "mall_cs"},
            "to": {"uid": "conv", "role": "user"}, "content": text}


@unittest.skipUnless(shutil.which("node"), "Node required for the synthetic DOM")
class LoadedDuplicateConflictTests(unittest.TestCase):
    def read(self, rows):
        harness = reader_harness.PddReaderHarnessTests("test_loaded_native_ids_are_scoped_and_trigger_remains_last")
        out = harness.run_harness(build_snapshot_script("pinduoduo"), rows, buyer(101, "current"))
        self.assertEqual(out["clicks"], 0)
        return normalize_snapshot(out["result"], "pinduoduo")

    def test_same_old_id_conflicting_text_blocks_in_either_order(self):
        for rows in ([buyer(100, "a"), buyer(100, "b"), buyer(101, "current")],
                     [buyer(100, "b"), buyer(100, "a"), buyer(101, "current")]):
            with self.subTest(rows=rows):
                data = self.read(rows)
                self.assertFalse(data["replyable"])
                self.assertIn("CONVERSATION_MODEL_BASELINE_UNVERIFIED", data["diagnostics"])

    def test_same_old_id_conflicting_direction_blocks_in_either_order(self):
        for rows in ([buyer(100, "a"), seller(100, "a"), buyer(101, "current")],
                     [seller(100, "a"), buyer(100, "a"), buyer(101, "current")]):
            with self.subTest(rows=rows):
                self.assertFalse(self.read(rows)["replyable"])

    def test_consistent_duplicate_or_missing_text_keeps_prior_behavior(self):
        for rows in ([buyer(100, "a"), buyer(100, "a"), buyer(101, "current")],
                     [buyer(100, ""), buyer(100, "a"), buyer(101, "current")], []):
            with self.subTest(rows=rows):
                self.assertTrue(self.read(rows)["replyable"])

    def test_unknown_role_nontext_and_unscoped_rows_are_not_called_conflicts(self):
        unknown = buyer(100, "b", "unknown")
        card = buyer(100, "b"); card["type"] = 99
        scopeless = buyer(100, "b"); scopeless.pop("to")
        for row in (unknown, card, scopeless):
            with self.subTest(row=row):
                self.assertTrue(self.read([buyer(100, "a"), row, buyer(101, "current")])["replyable"])

    def test_unknown_rows_do_not_hide_later_confirmed_conflict(self):
        unknown = buyer(100, "unknown body", "unknown")
        scopeless = buyer(100, "unscoped body"); scopeless.pop("to")
        rows = [buyer(100, "a"), unknown, scopeless, buyer(100, "b"), buyer(101, "current")]
        self.assertFalse(self.read(rows)["replyable"])

    def test_same_id_edit_disagreement_blocks_until_representations_agree(self):
        stale, updated = buyer(100, "before edit"), buyer(100, "after edit")
        self.assertFalse(self.read([stale, updated, buyer(101, "current")])["replyable"])
        self.assertTrue(self.read([updated, updated, buyer(101, "current")])["replyable"])

    def test_consistent_repetitions_and_existing_length_limit(self):
        row, trigger = buyer(100, "a"), buyer(101, "current")
        data = self.read([row] * 998 + [trigger])
        self.assertTrue(data["replyable"])
        self.assertEqual(data["baseline"]["model_message_ids"], ["100", "101"])
        self.assertFalse(self.read([row] * 999 + [trigger])["replyable"])

    def test_conflicting_old_id_blocks_native_input(self):
        source = (Path(__file__).resolve().parents[1] / "core/reception_pinduoduo_snapshot.js").read_text(encoding="utf8")
        marker = "const app={__vue__:{$store:{state:{chatList}}}};"
        self.assertEqual(SENDER_HARNESS.count(marker), 1)
        setup = ("chatList[0].messageList=[{msg_id:'old',type:0,from:{uid:'conv',role:'user'},"
                 "to:{uid:'shop-actual-1',role:'mall_cs'},content:'a'},"
                 "{msg_id:'old',type:0,from:{uid:'conv',role:'user'},"
                 "to:{uid:'shop-actual-1',role:'mall_cs'},content:'b'}];\n")
        proc = subprocess.run([shutil.which("node"), "-e", SENDER_HARNESS.replace(marker, setup + marker)],
                              input=json.dumps(dict(scenario="normal", source=source, generated=None)),
                              text=True, encoding="utf8", capture_output=True, check=True, timeout=10)
        out = json.loads(proc.stdout)
        self.assertFalse(out["before"]["replyable"])
        self.assertEqual(out["first"]["status"], "BLOCKED")
        self.assertEqual((out["clicks"], out["inputs"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
